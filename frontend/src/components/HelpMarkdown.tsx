import type { ComponentProps, ReactNode } from "react";
import { isValidElement } from "react";
import type { Element, Root, RootContent } from "hast";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router";

import { HELP_IMAGES } from "../lib/help";
import { helpHeadingSlug } from "../lib/helpHeadings";
import { NewTabLink } from "./NewTabLink";
import { ZoomableImage } from "./ScreenshotLightbox";

function markdownText(node: ReactNode): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(markdownText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return markdownText(node.props.children);
  }
  return "";
}

type HeadingTag = "h1" | "h2" | "h3" | "h4" | "h5" | "h6";

type HelpHeadingProps = ComponentProps<"h1"> & { node?: unknown };

function createHelpHeading(Tag: HeadingTag) {
  return function HelpHeading(props: HelpHeadingProps) {
    const rest = { ...props };
    delete rest.node;
    const { children, ...headingProps } = rest;
    return (
      <Tag
        {...headingProps}
        id={helpHeadingSlug(markdownText(children))}
        tabIndex={-1}
      >
        {children}
      </Tag>
    );
  };
}

const components = {
  a: HelpLink,
  img: HelpImage,
  h1: createHelpHeading("h1"),
  h2: createHelpHeading("h2"),
  h3: createHelpHeading("h3"),
  h4: createHelpHeading("h4"),
  h5: createHelpHeading("h5"),
  h6: createHelpHeading("h6"),
};

/**
 * Article tables are capability/reference matrices whose first column is
 * the row's subject (a capability, a marker, a setting). Promote the first
 * body cell of every row to a row header (th with scope row) so screen
 * readers announce the row label when navigating cells, and stamp explicit
 * column scope on header cells, matching the app-wide table semantics
 * standard. Header rows are unaffected by the row promotion because their
 * cells are already th elements.
 */
function rehypeTableHeaderScope() {
  return (tree: Root) => {
    const visit = (node: Root | Element) => {
      if (node.type === "element" && node.tagName === "thead") {
        for (const row of node.children) {
          if (row.type !== "element" || row.tagName !== "tr") continue;
          for (const cell of row.children) {
            if (cell.type === "element" && cell.tagName === "th") {
              cell.properties = { ...cell.properties, scope: "col" };
            }
          }
        }
      }
      if (node.type === "element" && node.tagName === "tr") {
        const firstCell = node.children.find(
          (child): child is Element =>
            child.type === "element" &&
            (child.tagName === "td" || child.tagName === "th"),
        );
        if (firstCell && firstCell.tagName === "td") {
          firstCell.tagName = "th";
          firstCell.properties = { ...firstCell.properties, scope: "row" };
        }
      }
      for (const child of node.children as RootContent[]) {
        if (child.type === "element") visit(child);
      }
    };
    visit(tree);
  };
}

/** Render help-article Markdown. Internal `/…` links use SPA navigation. */
export function HelpMarkdown({ text }: { text: string }) {
  return (
    <div className="help-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeTableHeaderScope]}
        components={components}
      >
        {text}
      </ReactMarkdown>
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
  const hashIndex = mdMatch ? mdMatch[0].indexOf("#") : -1;
  const hashSuffix = hashIndex >= 0 ? mdMatch?.[0].slice(hashIndex) : "";
  const href = mdMatch
    ? `/help/${mdMatch[0].split(/[?#]/)[0].split("/").pop()!.replace(/\.md$/, "")}${hashSuffix}`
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
