import {
  Children,
  isValidElement,
  useEffect,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import ReactMarkdown from "react-markdown";
import {
  highlightCode,
  type HighlightSegment,
} from "../lib/codeHighlight";
import { NewTabLink } from "./NewTabLink";
import { withObserverParam } from "../lib/observer";

/** Render an annotation body as Markdown with compact list styling. */
export function AnnotationMarkdown({ text }: { text: string }) {
  return (
    <div className="annotation-body">
      <ReactMarkdown components={{ pre: MarkdownPre, a: MarkdownLink, img: MarkdownImage }}>
        {text}
      </ReactMarkdown>
    </div>
  );
}

/** Image override: quiz images use the shared private image endpoint, so
 * observer mode must carry its explicit target query into direct ``src``
 * requests just as it does for JSON API reads. Other image URLs are unchanged. */
function MarkdownImage(props: ComponentProps<"img"> & { node?: unknown }) {
  const rest = { ...props };
  delete rest.node;
  const src = typeof rest.src === "string" ? rest.src : "";
  const isQuizImage = /^\/api\/v1\/courses\/[^/]+\/quizzes\/[^/]+\/images\//.test(src);
  return <img {...rest} src={isQuizImage ? withObserverParam(src) : src} />;
}

/** Anchor override: annotation links always open in a new tab. */
function MarkdownLink(props: ComponentProps<"a"> & { node?: unknown }) {
  const rest = { ...props };
  delete rest.node;
  return <NewTabLink {...rest} />;
}

/** Highlighted fenced code block; falls back to plain text while loading or unsupported. */
function HighlightedCode({
  text,
  language,
}: {
  text: string;
  language: string | null;
}) {
  const key = `${language ?? ""}\n${text}`;
  const [result, setResult] = useState<{
    key: string;
    segs: HighlightSegment[] | null;
  } | null>(null);

  useEffect(() => {
    let live = true;
    void highlightCode(text, language ?? "").then((segs) => {
      if (live) setResult({ key, segs });
    });
    return () => {
      live = false;
    };
  }, [text, language, key]);

  const segs = result?.key === key ? result.segs : null;
  if (!segs) return <code>{text}</code>;
  return (
    <code>
      {segs.map((seg, i) =>
        seg.className ? (
          <span key={i} className={seg.className}>
            {text.slice(seg.start, seg.end)}
          </span>
        ) : (
          text.slice(seg.start, seg.end)
        ),
      )}
    </code>
  );
}

/** react-markdown `pre` override: tokenize fenced code blocks by language. */
function MarkdownPre(props: ComponentProps<"pre">) {
  const { children, ...rest } = props;
  const child = Children.toArray(children).find(isValidElement);
  if (child && child.type === "code") {
    const codeProps = child.props as {
      className?: string;
      children?: ReactNode;
    };
    const language =
      /language-([\w-]+)/.exec(codeProps.className ?? "")?.[1] ?? null;
    const raw = codeProps.children;
    const text = Array.isArray(raw) ? raw.join("") : String(raw ?? "");
    return (
      <pre {...rest}>
        <HighlightedCode text={text} language={language} />
      </pre>
    );
  }
  return <pre {...rest}>{children}</pre>;
}
