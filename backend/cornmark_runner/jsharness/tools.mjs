// Trusted runner tooling for JavaScript code projects (ADR 0088).
// Runs inside the sandbox image under `node`; never imports student
// code. Two subcommands used by the package/env-build shell scripts:
//
//   manifest <out-package.json> <deps-file> [more-deps-files...]
//       Merge validated `name[@range]` spec lines (the same grammar
//       cornmark_runner.jsdeps enforces) into a package.json
//       dependencies map. Bare names get the "*" range.
//
//   freeze <node_modules-dir> [more-dirs...]
//       Print sorted unique `name@version` lines for every installed
//       top-level package (scoped packages included). Missing dirs are
//       skipped; unreadable package.json files are ignored.

import fs from "node:fs";
import path from "node:path";

const MAX_DEPS_LINES = 10000;
const MAX_FREEZE_LINES = 100000;

function fail(message) {
  process.stderr.write(`tools.mjs: ${message}\n`);
  process.exit(2);
}

// Parse one validated spec line into { name, range }. Input comes from
// jsdeps.validate_dependencies output (`name` or `name@range`,
// optionally `@scope/name[@range]`), so parsing is deliberately lenient
// — malformed lines are skipped rather than fatal.
function parseSpecLine(line) {
  const spec = line.trim();
  if (!spec || spec.startsWith("#")) return null;
  let name;
  let range = "*";
  if (spec.startsWith("@")) {
    const slash = spec.indexOf("/");
    if (slash < 0) return null;
    const rest = spec.slice(slash + 1);
    const at = rest.lastIndexOf("@");
    if (at > 0) {
      name = spec.slice(0, slash + 1) + rest.slice(0, at);
      range = rest.slice(at + 1) || "*";
    } else {
      name = spec;
    }
  } else {
    const at = spec.lastIndexOf("@");
    if (at > 0) {
      name = spec.slice(0, at);
      range = spec.slice(at + 1) || "*";
    } else {
      name = spec;
    }
  }
  if (!name || name.includes("/") && !name.startsWith("@")) return null;
  if (name.split("/").length > 2) return null;
  return { name, range };
}

function cmdManifest(args) {
  const [outFile, ...depFiles] = args;
  if (!outFile || depFiles.length === 0) {
    fail("usage: tools.mjs manifest <out-package.json> <deps-file> [more...]");
  }
  const dependencies = {};
  let count = 0;
  for (const depFile of depFiles) {
    let text;
    try {
      text = fs.readFileSync(depFile, "utf8");
    } catch {
      continue; // optional extra-deps file may not exist
    }
    for (const raw of text.split("\n")) {
      const parsed = parseSpecLine(raw);
      if (!parsed) continue;
      dependencies[parsed.name] = parsed.range;
      count += 1;
      if (count > MAX_DEPS_LINES) fail("too many dependency lines");
    }
  }
  const manifest = { private: true, dependencies };
  fs.mkdirSync(path.dirname(outFile), { recursive: true });
  fs.writeFileSync(outFile, JSON.stringify(manifest, null, 2) + "\n");
}

function packageDirName(dir) {
  // Returns [{name, dir}] for every direct child package of a
  // node_modules dir, expanding one level of @scope directories.
  const out = [];
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return out;
  }
  for (const entry of entries) {
    if (!entry.isDirectory() || entry.name.startsWith(".")) continue;
    if (entry.name.startsWith("@")) {
      let scoped;
      try {
        scoped = fs.readdirSync(path.join(dir, entry.name), { withFileTypes: true });
      } catch {
        continue;
      }
      for (const sub of scoped) {
        if (sub.isDirectory()) {
          out.push({ name: `${entry.name}/${sub.name}`, dir: path.join(dir, entry.name, sub.name) });
        }
      }
    } else {
      out.push({ name: entry.name, dir: path.join(dir, entry.name) });
    }
  }
  return out;
}

function cmdFreeze(args) {
  if (args.length === 0) fail("usage: tools.mjs freeze <node_modules-dir> [more...]");
  const resolved = new Set();
  for (const dir of args) {
    for (const pkg of packageDirName(dir)) {
      let meta;
      try {
        meta = JSON.parse(fs.readFileSync(path.join(pkg.dir, "package.json"), "utf8"));
      } catch {
        continue;
      }
      const name = typeof meta.name === "string" && meta.name ? meta.name : pkg.name;
      const version = typeof meta.version === "string" && meta.version ? meta.version : "";
      if (name && version) resolved.add(`${name}@${version}`);
      if (resolved.size > MAX_FREEZE_LINES) fail("too many installed packages");
    }
  }
  process.stdout.write([...resolved].sort().join("\n") + (resolved.size ? "\n" : ""));
}

const [command, ...args] = process.argv.slice(2);
if (command === "manifest") cmdManifest(args);
else if (command === "freeze") cmdFreeze(args);
else fail("unknown command (expected 'manifest' or 'freeze')");
