import type { ComponentProps } from "react";
import ReactMarkdown from "react-markdown";
import { Link } from "react-router";

import { HELP_IMAGES } from "../lib/help";
import { NewTabLink } from "./NewTabLink";
import { ZoomableImage } from "./ScreenshotLightbox";

/** Render help-article Markdown. Internal `/…` links use SPA navigation. */
export function HelpMarkdown({ text }: { text: string }) {
  return (
    <div className="help-body">
      <ReactMarkdown components={{ a: HelpLink, img: HelpImage }}>{text}</ReactMarkdown>
    </div>
  );
}

/**
 * Article images resolve through the bundled `HELP_IMAGES` map (keyed by
 * basename, so `images/foo.png` and `foo.png` both work). Unknown sources
 * render as written so external URLs still function.
 */
function HelpImage(props: ComponentProps<"img"> & { node?: unknown }) {
  const rest = { ...props };
  delete rest.node;
  const { src, alt, ...imgProps } = rest;
  // Only relative sources resolve through the bundle — an absolute URL
  // whose basename happens to match a help image must stay external.
  const isRelative = typeof src === "string" && !/^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(src);
  const bundled =
    isRelative && typeof src === "string"
      ? HELP_IMAGES.get(src.split("/").pop() ?? src)
      : undefined;
  return (
    <ZoomableImage src={bundled ?? src} alt={alt ?? ""} {...imgProps} />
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
  if (href?.startsWith("/") && !href.startsWith("//")) {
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
    <NewTabLink href={href} {...anchorProps}>
      {children}
    </NewTabLink>
  );
}
