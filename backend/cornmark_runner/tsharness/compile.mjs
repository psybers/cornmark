// Trusted TypeScript compile helper for CornMark code projects
// (ADR 0090). Runs inside the sandbox image under `node`; never
// imports student code — it only transpiles source text.
//
//   node compile.mjs src <src_dir> <out_dir>
//       Transpile every .ts/.mts/.cts file under <src_dir> into
//       <out_dir> (preserving relative paths) and copy every other
//       non-node_modules file verbatim, so <out_dir> is a runnable
//       JavaScript mirror of the submission:
//         .mts → .mjs (ESM), .cts → .cjs (CommonJS),
//         .ts  → .js  (module kind from nearest package.json "type",
//                       exactly the rule Node applies to .js files).
//       .d.ts/.d.mts/.d.cts declaration files and node_modules are
//       skipped entirely. Transpile-only: type errors are ignored —
//       ts.transpileModule never type-checks.
//
//   node compile.mjs test <in_file> <out_file>
//       Transpile one instructor unit-test source to ESM and rewrite
//       '../src/…' module specifiers to '../build/…' so the test keeps
//       the JavaScript '../src/' authoring convention while resolving
//       the compiled tree mounted at /work/build.
//
// The `typescript` package is baked into the image at
// /opt/cornmark-ts (npm --prefix install); CORNMARK_TS_ROOT overrides
// the search root for local development/tests.

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const TS_ROOTS = [process.env.CORNMARK_TS_ROOT, "/opt/cornmark-ts"].filter(Boolean);

function loadTypescript() {
  for (const root of TS_ROOTS) {
    try {
      // createRequire resolves <root>/node_modules/typescript; the
      // anchor file need not exist — resolution is path-based.
      return createRequire(path.join(root, "package.json"))("typescript");
    } catch {
      // try the next root
    }
  }
  process.stderr.write(
    "compile.mjs: cannot resolve the 'typescript' package " +
      `(searched: ${TS_ROOTS.join(", ") || "(none)"}); ` +
      "set CORNMARK_TS_ROOT to a directory whose node_modules contains it.\n",
  );
  process.exit(2);
}

const ts = loadTypescript();

const TS_EXTS = new Set([".ts", ".mts", ".cts"]);
const DECLARATION_SUFFIXES = [".d.ts", ".d.mts", ".d.cts"];
const MAX_FILES = 50000;

function fail(message) {
  process.stderr.write(`compile.mjs: ${message}\n`);
  process.exit(1);
}

function lowerExt(name) {
  const dot = name.lastIndexOf(".");
  return dot < 0 ? "" : name.slice(dot).toLowerCase();
}

function isDeclarationFile(rel) {
  const lower = rel.toLowerCase();
  return DECLARATION_SUFFIXES.some((suffix) => lower.endsWith(suffix));
}

function isTsSource(rel) {
  return TS_EXTS.has(lowerExt(rel)) && !isDeclarationFile(rel);
}

// Nearest package.json "type" walking up from the file's directory to
// (and including) the source root — the same rule worker.mjs's
// moduleFormat applies at execution time under /work/build, where the
// copied package.json files land at identical relative paths.
function moduleKindFor(srcDir, rel) {
  const ext = lowerExt(rel);
  if (ext === ".mts") return ts.ModuleKind.ESNext;
  if (ext === ".cts") return ts.ModuleKind.CommonJS;
  let dir = path.join(srcDir, path.dirname(rel));
  const root = path.resolve(srcDir);
  for (;;) {
    try {
      const meta = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
      if (meta && meta.type === "module") return ts.ModuleKind.ESNext;
      return ts.ModuleKind.CommonJS;
    } catch {
      // Missing/unreadable package.json: keep walking, like Node.
    }
    if (path.resolve(dir) === root) return ts.ModuleKind.CommonJS;
    const parent = path.dirname(dir);
    if (parent === dir) return ts.ModuleKind.CommonJS;
    dir = parent;
  }
}

function outExtFor(rel) {
  const ext = lowerExt(rel);
  if (ext === ".mts") return ".mjs";
  if (ext === ".cts") return ".cjs";
  return ".js";
}

function transpile(text, fileName, moduleKind) {
  const result = ts.transpileModule(text, {
    fileName,
    reportDiagnostics: false,
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: moduleKind,
      esModuleInterop: true,
      allowSyntheticDefaultImports: true,
      sourceMap: false,
      inlineSources: false,
      removeComments: false,
      newLine: ts.NewLineKind.LineFeed,
    },
  });
  return result.outputText;
}

function* walk(dir) {
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch (err) {
    fail(`cannot read ${dir}: ${err.message}`);
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules") continue;
      yield* walk(full);
    } else if (entry.isFile()) {
      yield full;
    }
    // Symlinks and other non-regular entries are skipped: the archive
    // extractor does not produce them, and following them could escape
    // the source tree.
  }
}

function cmdSrc(args) {
  const [srcDir, outDir] = args;
  if (!srcDir || !outDir) fail("usage: compile.mjs src <src_dir> <out_dir>");
  const srcRoot = path.resolve(srcDir);
  const outRoot = path.resolve(outDir);
  // Distinct sources can map to the same output path (foo.ts→foo.js
  // vs a verbatim foo.js, or case variants); whichever wrote last would
  // win nondeterministically, so collisions are a hard compile error.
  const claimed = new Set();
  let count = 0;
  for (const file of walk(srcRoot)) {
    count += 1;
    if (count > MAX_FILES) fail("too many files in submission");
    const rel = path.relative(srcRoot, file).split(path.sep).join("/");
    if (isDeclarationFile(rel)) continue;
    const outRel = isTsSource(rel)
      ? rel.slice(0, rel.length - lowerExt(rel).length) + outExtFor(rel)
      : rel;
    if (claimed.has(outRel)) fail(`output path collision: ${outRel}`);
    claimed.add(outRel);
    const outPath = path.join(outRoot, outRel);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    if (isTsSource(rel)) {
      let text;
      try {
        text = fs.readFileSync(file, "utf8");
      } catch (err) {
        fail(`cannot read ${rel}: ${err.message}`);
      }
      const kind = moduleKindFor(srcRoot, rel);
      fs.writeFileSync(outPath, transpile(text, rel, kind));
    } else {
      fs.copyFileSync(file, outPath);
    }
  }
}

// Module specifiers in import/export-from/dynamic-import/require
// position that reference the submission source tree as '../src/…'
// (the JavaScript unit-test convention). Rewritten to '../build/…' so
// the transpiled test resolves the compiled output mounted there.
const SRC_SPEC_RE =
  /(\bfrom\s*|\bimport\s*\(\s*|\brequire\s*\(\s*|\bimport\s+)(['"])(\.\.\/src(?:\/[^'"]*)?)\2/g;

// Instructors may write the TS source extension in the specifier
// ('../src/calc.ts'); the emitted file carries the JS extension, so
// map it the same way cmdSrc does.
const EMITTED_EXT = { ts: ".js", mts: ".mjs", cts: ".cjs" };
const TS_SPEC_EXT_RE = /\.(ts|mts|cts)$/i;

function rewriteSrcSpecifiers(text) {
  return text.replace(SRC_SPEC_RE, (match, prefix, quote, spec) => {
    let rest = spec === "../src" ? "" : spec.slice("../src".length);
    const ext = rest.match(TS_SPEC_EXT_RE);
    if (ext) {
      rest = `${rest.slice(0, -ext[0].length)}${EMITTED_EXT[ext[1].toLowerCase()]}`;
    }
    return `${prefix}${quote}../build${rest}${quote}`;
  });
}

function cmdTest(args) {
  const [inFile, outFile] = args;
  if (!inFile || !outFile) fail("usage: compile.mjs test <in_file> <out_file>");
  let text;
  try {
    text = fs.readFileSync(inFile, "utf8");
  } catch (err) {
    fail(`cannot read ${inFile}: ${err.message}`);
  }
  const out = transpile(text, path.basename(inFile), ts.ModuleKind.ESNext);
  fs.mkdirSync(path.dirname(outFile), { recursive: true });
  fs.writeFileSync(outFile, rewriteSrcSpecifiers(out));
}

const [command, ...args] = process.argv.slice(2);
if (command === "src") cmdSrc(args);
else if (command === "test") cmdTest(args);
else fail("unknown command (expected 'src' or 'test')");
