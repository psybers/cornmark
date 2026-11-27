import type { ComponentProps } from "react";
import ReactMarkdown from "react-markdown";
import { Link } from "react-router";

/** Render help-article Markdown. Internal `/…` links use SPA navigation. */
export function HelpMarkdown({ text }: { text: string }) {
  return (
    <div className="help-body">
      <ReactMarkdown components={{ a: HelpLink }}>{text}</ReactMarkdown>
    </div>
  );
}

/** Anchor override: `/…` hrefs route inside the SPA, externals open safely. */
function HelpLink(props: ComponentProps<"a"> & { node?: unknown }) {
  const rest = { ...props };
  delete rest.node;
  const { href: rawHref, children, ...anchorProps } = rest;
  // Articles cross-link by filename (`other-article.md`, optionally with a
  // `?`/`#` suffix); resolve relative .md links to the SPA route for that
  // article. Absolute URLs — including external .md files — are untouched.
  const mdMatch = rawHref ? /^([^\s/?#]+\/)*[^\s/?#]+\.md(?:[?#].*)?$/.exec(rawHref) : null;
  const href = mdMatch
    ? `/help/${mdMatch[0].split(/[?#]/)[0].split("/").pop()!.replace(/\.md$/, "")}`
    : rawHref;
  if (href?.startsWith("/")) {
    return (
      <Link to={href} {...anchorProps}>
        {children}
      </Link>
    );
  }
  if (href?.startsWith("#")) {
    return (
      <a href={href} {...anchorProps}>
        {children}
      </a>
    );
  }
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" {...anchorProps}>
      {children}
    </a>
  );
}
