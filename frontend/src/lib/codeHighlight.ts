import Prism from "prismjs";

// Prism language components are plain scripts that reference a global
// `Prism`; expose the bundled instance before any component loads.
(globalThis as { Prism?: unknown }).Prism = Prism;

export interface HighlightSegment {
  /** Start offset (inclusive) in the source text. */
  start: number;
  /** End offset (exclusive) in the source text. */
  end: number;
  /** Space-separated token classes, e.g. "token keyword"; "" for plain text. */
  className: string;
}

const COMPONENT_LOADERS: Record<string, () => Promise<unknown>> = {
  markup: () => import("prismjs/components/prism-markup.js"),
  css: () => import("prismjs/components/prism-css.js"),
  clike: () => import("prismjs/components/prism-clike.js"),
  javascript: () => import("prismjs/components/prism-javascript.js"),
  typescript: () => import("prismjs/components/prism-typescript.js"),
  jsx: () => import("prismjs/components/prism-jsx.js"),
  tsx: () => import("prismjs/components/prism-tsx.js"),
  python: () => import("prismjs/components/prism-python.js"),
  java: () => import("prismjs/components/prism-java.js"),
  c: () => import("prismjs/components/prism-c.js"),
  cpp: () => import("prismjs/components/prism-cpp.js"),
  haskell: () => import("prismjs/components/prism-haskell.js"),
  prolog: () => import("prismjs/components/prism-prolog.js"),
  csharp: () => import("prismjs/components/prism-csharp.js"),
  go: () => import("prismjs/components/prism-go.js"),
  rust: () => import("prismjs/components/prism-rust.js"),
  ruby: () => import("prismjs/components/prism-ruby.js"),
  php: () => import("prismjs/components/prism-php.js"),
  "markup-templating": () =>
    import("prismjs/components/prism-markup-templating.js"),
  swift: () => import("prismjs/components/prism-swift.js"),
  kotlin: () => import("prismjs/components/prism-kotlin.js"),
  scala: () => import("prismjs/components/prism-scala.js"),
  bash: () => import("prismjs/components/prism-bash.js"),
  sql: () => import("prismjs/components/prism-sql.js"),
  json: () => import("prismjs/components/prism-json.js"),
  yaml: () => import("prismjs/components/prism-yaml.js"),
  markdown: () => import("prismjs/components/prism-markdown.js"),
};

// Component dependencies from prismjs/components.json; core already ships
// markup, css, clike, and javascript.
const LANGUAGE_DEPS: Record<string, string[]> = {
  css: ["markup"],
  javascript: ["clike"],
  typescript: ["javascript"],
  jsx: ["markup", "javascript"],
  tsx: ["jsx", "typescript"],
  java: ["clike"],
  c: ["clike"],
  cpp: ["c"],
  csharp: ["clike"],
  go: ["clike"],
  kotlin: ["clike"],
  ruby: ["clike"],
  scala: ["java"],
  php: ["markup-templating"],
  markdown: ["markup"],
};

const EXT_LANGUAGE: Record<string, string> = {
  py: "python",
  pyi: "python",
  js: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  jsx: "jsx",
  ts: "typescript",
  mts: "typescript",
  cts: "typescript",
  tsx: "tsx",
  java: "java",
  c: "c",
  h: "c",
  cpp: "cpp",
  cc: "cpp",
  cxx: "cpp",
  "c++": "cpp",
  hpp: "cpp",
  hxx: "cpp",
  hs: "haskell",
  lhs: "haskell",
  pl: "prolog",
  plt: "prolog",
  pro: "prolog",
  cs: "csharp",
  go: "go",
  rs: "rust",
  rb: "ruby",
  php: "php",
  swift: "swift",
  kt: "kotlin",
  kts: "kotlin",
  scala: "scala",
  sc: "scala",
  sh: "bash",
  bash: "bash",
  zsh: "bash",
  sql: "sql",
  json: "json",
  yml: "yaml",
  yaml: "yaml",
  html: "markup",
  htm: "markup",
  xml: "markup",
  svg: "markup",
  css: "css",
  md: "markdown",
  markdown: "markdown",
};

// Common Markdown fence names that differ from Prism component names.
const LANGUAGE_ALIASES: Record<string, string> = {
  shell: "bash",
  console: "bash",
  zsh: "bash",
  golang: "go",
  objc: "objectivec",
  "c#": "csharp",
  "c++": "cpp",
  plaintext: "none",
  text: "none",
};

export function languageForPath(path: string): string | null {
  const base = path.split("/").pop() ?? path;
  const dot = base.lastIndexOf(".");
  if (dot <= 0) return null;
  return EXT_LANGUAGE[base.slice(dot + 1).toLowerCase()] ?? null;
}

const ensured = new Set<string>();

function ensureComponent(name: string): Promise<void> {
  if (ensured.has(name) || Prism.languages[name]) {
    ensured.add(name);
    return Promise.resolve();
  }
  const loader = COMPONENT_LOADERS[name];
  if (!loader) return Promise.resolve();
  return Promise.all((LANGUAGE_DEPS[name] ?? []).map(ensureComponent))
    .then(loader)
    .then(() => {
      ensured.add(name);
    });
}

function tokenize(grammar: Prism.Grammar, text: string): HighlightSegment[] {
  const out: HighlightSegment[] = [];
  const walk = (
    nodes: ReadonlyArray<string | Prism.Token>,
    classes: string[],
    offset: number,
  ): number => {
    let pos = offset;
    for (const node of nodes) {
      if (typeof node === "string") {
        if (node.length > 0) {
          out.push({ start: pos, end: pos + node.length, className: classes.join(" ") });
        }
        pos += node.length;
        continue;
      }
      const aliases =
        node.alias == null ? [] : Array.isArray(node.alias) ? node.alias : [node.alias];
      const inner = [
        ...classes,
        `token ${node.type}`,
        ...aliases.map((a) => `token ${a}`),
      ];
      const content = Array.isArray(node.content) ? node.content : [node.content];
      pos = walk(content, inner, pos);
    }
    return pos;
  };
  walk(Prism.tokenize(text, grammar), [], 0);
  return out;
}

function tokenizeLanguage(
  text: string,
  language: string,
): HighlightSegment[] | null {
  const grammar = Prism.languages[language];
  if (!grammar || typeof grammar !== "object") return null;
  try {
    return tokenize(grammar, text);
  } catch {
    return null;
  }
}

/**
 * Tokenize `text` for the language matching `path`'s extension.
 * Returns null when the file type is unsupported or highlighting fails.
 */
export async function highlightFile(
  text: string,
  path: string,
): Promise<HighlightSegment[] | null> {
  const language = languageForPath(path);
  if (!language) return null;
  try {
    await ensureComponent(language);
  } catch {
    return null;
  }
  return tokenizeLanguage(text, language);
}

/**
 * Tokenize `text` for an explicit language name (e.g. a Markdown fence
 * info string like "python" or "js"). Returns null when unsupported.
 */
export async function highlightCode(
  text: string,
  languageName: string,
): Promise<HighlightSegment[] | null> {
  const key = languageName.toLowerCase();
  const aliased = LANGUAGE_ALIASES[key] ?? key;
  if (aliased === "none") return null;
  const language =
    EXT_LANGUAGE[aliased] ??
    (COMPONENT_LOADERS[aliased] ? aliased : null);
  if (!language) return null;
  try {
    await ensureComponent(language);
  } catch {
    return null;
  }
  return tokenizeLanguage(text, language);
}
