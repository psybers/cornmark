// In-sandbox worker for JavaScript function tests (ADR 0088).
//
// Invoked by cornmark_runner.javascript_harness as:
//   node worker.mjs        # spec JSON on stdin
//
// The spec carries { file, src_dir, function, arguments: [literal-src],
// nonce }. The worker loads the student module (ESM or CommonJS,
// detected from extension + nearest package.json "type"), resolves the
// named export, parses the Python-literal argument sources, invokes the
// function (awaiting thenables), encodes the result with the shared
// tagged-JSON scheme from cornmark_runner.literals, and prints a single
// nonce-tagged __CORNMARK_RESULT__ marker line on stdout. Diagnostics
// go to stderr.
//
// Security contract (same as the Python/Java workers): the spec arrives
// over stdin and is never written to disk; student code only runs inside
// this bounded subprocess; expected outputs/matchers never enter the
// sandbox; the result marker is nonce-tagged so student prints cannot
// forge outcomes.

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const RESULT_MARKER = "__CORNMARK_RESULT__ ";
const MAX_SPEC_BYTES = 32 * 1024 * 1024;
const MAX_OUTPUT = 1024 * 1024; // bound on encoded result payload
// Mirrors cornmark_runner.literals encode limits.
const MAX_ENCODE_DEPTH = 100;
const MAX_ENCODE_NODES = 200_000;
const MAX_LITERAL_SOURCE = 8000;

// A Python tuple argument/result stays distinguishable from a list so
// ``(1, 2)`` round-trips with the "tuple" tag. It IS an Array, so
// student code sees ordinary array semantics.
class TupleValue extends Array {}

class WorkerError extends Error {
  constructor(type, message) {
    super(message);
    this.type = type;
  }
}

function fail(type, message) {
  throw new WorkerError(type, String(message).slice(0, 2000));
}

// ---------------------------------------------------------------------------
// Python-literal-syntax parser (subset of ast.literal_eval)
// ---------------------------------------------------------------------------

class LiteralParser {
  constructor(src) {
    this.src = src;
    this.pos = 0;
  }

  error(message) {
    fail("BadLiteral", `${message} at offset ${this.pos}`);
  }

  skipWs() {
    while (this.pos < this.src.length && /\s/.test(this.src[this.pos])) this.pos += 1;
  }

  peek() {
    return this.src[this.pos];
  }

  expect(ch) {
    this.skipWs();
    if (this.src[this.pos] !== ch) this.error(`expected '${ch}'`);
    this.pos += 1;
  }

  matchWord(word) {
    if (this.src.startsWith(word, this.pos)) {
      const next = this.src[this.pos + word.length];
      if (next === undefined || !/[A-Za-z0-9_]/.test(next)) {
        this.pos += word.length;
        return true;
      }
    }
    return false;
  }

  parse() {
    this.skipWs();
    const value = this.parseValue();
    this.skipWs();
    if (this.pos !== this.src.length) this.error("trailing characters in literal");
    return value;
  }

  parseValue() {
    this.skipWs();
    const ch = this.peek();
    if (ch === "+" || ch === "-") {
      // Unary sign applies to numbers only (literal_eval parity).
      this.pos += 1;
      this.skipWs();
      const num = this.parseNumber();
      return ch === "-" ? -num : num;
    }
    if (ch === undefined) this.error("empty literal");
    if (this.matchWord("None")) return null;
    if (this.matchWord("True")) return true;
    if (this.matchWord("False")) return false;
    // Optional string/bytes prefix: r, b, u, rb, br (any case; f-strings
    // are not literals).
    const prefixMatch = /^([rRbBuU]{1,2})(?=['"])/.exec(this.src.slice(this.pos));
    if (prefixMatch) {
      const prefix = prefixMatch[1].toLowerCase();
      if (!("r" === prefix || "b" === prefix || "u" === prefix || "rb" === prefix || "br" === prefix)) {
        this.error("unsupported string prefix");
      }
      this.pos += prefixMatch[1].length;
      return this.parseString({ raw: prefix.includes("r"), isBytes: prefix.includes("b") });
    }
    if (ch === "'" || ch === '"') {
      // Implicit concatenation ('a' 'b') is valid literal_eval syntax.
      let value = this.parseString({ raw: false, isBytes: false });
      for (;;) {
        const save = this.pos;
        this.skipWs();
        const next = this.peek();
        if (next !== "'" && next !== '"') {
          this.pos = save;
          break;
        }
        const more = this.parseString({ raw: false, isBytes: false });
        value += more;
      }
      return value;
    }
    if (/[0-9]/.test(ch) || (ch === "." && /[0-9]/.test(this.src[this.pos + 1] || ""))) {
      return this.parseNumber();
    }
    if (ch === "[") return this.parseList();
    if (ch === "(") return this.parseTuple();
    if (ch === "{") return this.parseBrace();
    this.error(`unsupported literal at offset ${this.pos}`);
  }

  parseNumber() {
    const rest = this.src.slice(this.pos);
    const match = /^(?:0[xX][0-9a-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?)/.exec(rest);
    if (!match) this.error("expected a number");
    let text = match[0];
    this.pos += text.length;
    // Complex suffix (1j, 1.5j) — literal_eval accepts it but the shared
    // contract has no JS complex type; reject like the Java worker.
    if (/^[jJ]/.test(this.src.slice(this.pos))) {
      this.error("complex literals unsupported");
    }
    text = text.replace(/_/g, "");
    let value;
    if (/^0[xX]/.test(text)) value = parseInt(text, 16);
    else if (/^0[oO]/.test(text)) value = parseInt(text.slice(2), 8);
    else if (/^0[bB]/.test(text)) value = parseInt(text.slice(2), 2);
    else value = Number(text);
    if (!Number.isFinite(value)) this.error("non-finite numbers are not literals");
    return value;
  }

  parseString({ raw, isBytes }) {
    this.skipWs();
    const quote = this.peek();
    if (quote !== "'" && quote !== '"') this.error("expected a string quote");
    const triple = this.src.startsWith(quote.repeat(3), this.pos) ? quote.repeat(3) : quote;
    this.pos += triple.length;
    const units = []; // char codes for bytes
    const chars = []; // string chunks for text
    const push = (s) => {
      if (isBytes) {
        // Python bytes literals are ASCII/\xNN only.
        const code = s.codePointAt(0);
        if (s.length !== 1 || code === undefined || code > 0xff) {
          this.error("non-ASCII character in bytes literal");
        }
        units.push(code);
      } else {
        chars.push(s);
      }
    };
    while (this.pos < this.src.length) {
      if (this.src.startsWith(triple, this.pos)) {
        this.pos += triple.length;
        return isBytes ? Uint8Array.from(units) : chars.join("");
      }
      const ch = this.src[this.pos];
      if (ch === "\\") {
        this.pos += 1;
        if (this.pos >= this.src.length) this.error("unterminated escape");
        const esc = this.src[this.pos];
        this.pos += 1;
        if (raw) {
          // Raw strings keep the backslash; a backslash-escaped quote
          // still cannot terminate the literal (r'\'' is valid Python).
          push("\\");
          if (esc === quote || esc === "\\") {
            push(esc);
          } else {
            this.pos -= 1; // reprocess esc as a normal char
          }
          continue;
        }
        const simple = { n: "\n", t: "\t", r: "\r", b: "\b", f: "\f", v: "\v", a: "\x07" };
        if (esc in simple) {
          push(simple[esc]);
        } else if (esc === "\\" || esc === "'" || esc === '"') {
          push(esc);
        } else if (esc === "\n") {
          // Line continuation: contributes nothing.
        } else if (/[0-7]/.test(esc)) {
          let digits = esc;
          while (digits.length < 3 && /[0-7]/.test(this.src[this.pos] || "")) {
            digits += this.src[this.pos];
            this.pos += 1;
          }
          push(String.fromCharCode(parseInt(digits, 8)));
        } else if (esc === "x") {
          const hex = this.src.slice(this.pos, this.pos + 2);
          if (!/^[0-9a-fA-F]{2}$/.test(hex)) this.error("bad \\x escape");
          this.pos += 2;
          push(String.fromCharCode(parseInt(hex, 16)));
        } else if (esc === "u") {
          const hex = this.src.slice(this.pos, this.pos + 4);
          if (!/^[0-9a-fA-F]{4}$/.test(hex)) this.error("bad \\u escape");
          this.pos += 4;
          push(String.fromCharCode(parseInt(hex, 16)));
        } else if (esc === "U") {
          const hex = this.src.slice(this.pos, this.pos + 8);
          if (!/^[0-9a-fA-F]{8}$/.test(hex)) this.error("bad \\U escape");
          this.pos += 8;
          push(String.fromCodePoint(parseInt(hex, 16)));
        } else if (esc === "N") {
          // \N{...} named escapes exist in Python but have no compact JS
          // equivalent; fail loudly rather than silently mis-parsing.
          this.error("unsupported \\N escape");
        } else {
          // Python keeps unknown escapes literally (\d → backslash+d).
          push("\\");
          push(esc);
        }
      } else {
        // Consume one full code point (surrogate pairs included).
        const code = this.src.codePointAt(this.pos);
        const s = String.fromCodePoint(code);
        this.pos += s.length;
        push(s);
      }
    }
    this.error("unterminated string");
  }

  parseList() {
    this.pos += 1; // '['
    const items = [];
    this.skipWs();
    if (this.peek() === "]") {
      this.pos += 1;
      return items;
    }
    for (;;) {
      items.push(this.parseValue());
      this.skipWs();
      const ch = this.peek();
      if (ch === ",") {
        this.pos += 1;
        this.skipWs();
        if (this.peek() === "]") {
          this.pos += 1;
          return items;
        }
        continue;
      }
      if (ch === "]") {
        this.pos += 1;
        return items;
      }
      this.error("expected ',' or ']'");
    }
  }

  parseTuple() {
    this.pos += 1; // '('
    this.skipWs();
    if (this.peek() === ")") {
      this.pos += 1;
      return new TupleValue();
    }
    const items = [];
    let sawComma = false;
    for (;;) {
      items.push(this.parseValue());
      this.skipWs();
      const ch = this.peek();
      if (ch === ",") {
        sawComma = true;
        this.pos += 1;
        this.skipWs();
        if (this.peek() === ")") {
          this.pos += 1;
          return TupleValue.from(items);
        }
        continue;
      }
      if (ch === ")") {
        this.pos += 1;
        // ``(x)`` is just x in Python; only a comma makes a tuple.
        if (!sawComma && items.length === 1) return items[0];
        return TupleValue.from(items);
      }
      this.error("expected ',' or ')'");
    }
  }

  parseBrace() {
    this.pos += 1; // '{'
    this.skipWs();
    if (this.peek() === "}") {
      this.pos += 1;
      return {}; // {} is an empty dict in Python
    }
    // Decide dict vs set by whether a ':' follows the first item.
    const first = this.parseValue();
    this.skipWs();
    if (this.peek() !== ":") {
      // set mode; `first` already parsed.
      const set = new Set([first]);
      for (;;) {
        const ch = this.peek();
        if (ch === ",") {
          this.pos += 1;
          this.skipWs();
          if (this.peek() === "}") {
            this.pos += 1;
            return set;
          }
          set.add(this.parseValue());
          this.skipWs();
          continue;
        }
        if (ch === "}") {
          this.pos += 1;
          return set;
        }
        this.error("expected ',' or '}'");
      }
    }
    // dict mode; `first` is the first key.
    const obj = {};
    let key = first;
    for (;;) {
      this.expect(":");
      obj[dictKey(key)] = this.parseValue();
      this.skipWs();
      const ch = this.peek();
      if (ch === ",") {
        this.pos += 1;
        this.skipWs();
        if (this.peek() === "}") {
          this.pos += 1;
          return obj;
        }
        key = this.parseValue();
        this.skipWs();
        if (this.peek() !== ":") this.error("expected ':' in dict");
        continue;
      }
      if (ch === "}") {
        this.pos += 1;
        return obj;
      }
      this.error("expected ',' or '}'");
    }
  }
}

function dictKey(key) {
  // JS object keys are strings; stringify non-string literal keys the
  // same way JSON would (documented contract limitation).
  if (typeof key === "string") return key;
  if (key === null) return "null";
  if (key === true) return "true";
  if (key === false) return "false";
  if (typeof key === "number" || typeof key === "bigint") return String(key);
  if (key instanceof Uint8Array) return Buffer.from(key).toString("latin1");
  if (key instanceof TupleValue || Array.isArray(key)) return JSON.stringify(key);
  return String(key);
}

function parseLiteralSource(src) {
  if (typeof src !== "string" || !src.trim()) {
    fail("BadLiteral", "expected a non-empty literal expression");
  }
  if (src.length > MAX_LITERAL_SOURCE) fail("BadLiteral", "literal source is too long");
  try {
    return new LiteralParser(src).parse();
  } catch (err) {
    if (err instanceof WorkerError) throw err;
    fail("BadLiteral", err.message);
  }
}

// ---------------------------------------------------------------------------
// Tagged-JSON result encoding (mirrors cornmark_runner.literals.encode_result)
// ---------------------------------------------------------------------------

class EncodeBudget {
  constructor() {
    this.nodes = 0;
  }
  tick() {
    this.nodes += 1;
    if (this.nodes > MAX_ENCODE_NODES) {
      fail("UnsupportedResult", "result is too large.");
    }
  }
}

// Deterministic JSON with sorted object keys — the same canonical form
// literals.canonical_json produces, needed to order dict/set members.
function canonicalJson(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(value[k])}`).join(",")}}`;
}

function compareCanonical(a, b) {
  const ja = canonicalJson(a);
  const jb = canonicalJson(b);
  return ja < jb ? -1 : ja > jb ? 1 : 0;
}

function encodeValue(value, depth, budget) {
  budget.tick();
  if (depth > MAX_ENCODE_DEPTH) fail("UnsupportedResult", "result is too deeply nested.");
  if (value === null || value === undefined) return { t: "none", v: null };
  const type = typeof value;
  if (type === "boolean") return { t: "bool", v: value };
  if (type === "number") {
    if (!Number.isFinite(value)) fail("UnsupportedResult", "result contains a non-finite number.");
    return Number.isSafeInteger(value) ? { t: "int", v: value } : { t: "float", v: value };
  }
  if (type === "bigint") {
    if (value > BigInt(Number.MAX_SAFE_INTEGER) || value < BigInt(Number.MIN_SAFE_INTEGER)) {
      fail("UnsupportedResult", "result integer exceeds the safe range.");
    }
    return { t: "int", v: Number(value) };
  }
  if (type === "string") return { t: "str", v: value };
  if (value instanceof Uint8Array || Buffer.isBuffer(value)) {
    return {
      t: "bytes",
      v: Buffer.from(value.buffer, value.byteOffset, value.byteLength).toString("base64"),
    };
  }
  if (value instanceof DataView) {
    return {
      t: "bytes",
      v: Buffer.from(value.buffer, value.byteOffset, value.byteLength).toString("base64"),
    };
  }
  if (value instanceof TupleValue) {
    return { t: "tuple", v: value.map((item) => encodeValue(item, depth + 1, budget)) };
  }
  if (Array.isArray(value)) {
    return { t: "list", v: value.map((item) => encodeValue(item, depth + 1, budget)) };
  }
  if (value instanceof Set) {
    const items = [...value].map((item) => encodeValue(item, depth + 1, budget));
    items.sort(compareCanonical);
    return { t: "set", v: items };
  }
  if (value instanceof Map) {
    const items = [...value.entries()].map(([k, v]) => [
      encodeValue(k, depth + 1, budget),
      encodeValue(v, depth + 1, budget),
    ]);
    items.sort((a, b) => compareCanonical(a[0], b[0]));
    return { t: "dict", v: items };
  }
  if (type === "object") {
    const proto = Object.getPrototypeOf(value);
    if (proto === Object.prototype || proto === null) {
      const items = Object.keys(value).map((k) => [
        { t: "str", v: k },
        encodeValue(value[k], depth + 1, budget),
      ]);
      items.sort((a, b) => compareCanonical(a[0], b[0]));
      return { t: "dict", v: items };
    }
  }
  fail("UnsupportedResult", `result type ${type} is not supported.`);
}

function encodeResult(value) {
  const encoded = encodeValue(value, 0, new EncodeBudget());
  if (JSON.stringify(encoded).length > MAX_OUTPUT) {
    fail("UnsupportedResult", "result is too large.");
  }
  return encoded;
}

// ---------------------------------------------------------------------------
// Module loading (ESM + CommonJS)
// ---------------------------------------------------------------------------

function isSourceExt(file) {
  return /\.(?:js|mjs|cjs)$/i.test(file);
}

// Nearest package.json "type" decides .js module format, walking up
// from the file's directory — the same rule Node applies. Missing or
// unreadable package.json files are skipped; the default is CommonJS.
function moduleFormat(file) {
  const ext = path.extname(file).toLowerCase();
  if (ext === ".mjs") return "module";
  if (ext === ".cjs") return "commonjs";
  let dir = path.dirname(file);
  for (;;) {
    const candidate = path.join(dir, "package.json");
    try {
      const meta = JSON.parse(fs.readFileSync(candidate, "utf8"));
      if (meta && meta.type === "module") return "module";
      return "commonjs";
    } catch {
      // Missing or invalid package.json: keep walking (Node stops at
      // the nearest *valid* one for "type" purposes closely enough for
      // our purposes — an invalid file surfaces as a load error either
      // way when the module system is ambiguous).
    }
    const parent = path.dirname(dir);
    if (parent === dir) return "commonjs";
    dir = parent;
  }
}

function isModuleObject(mod) {
  return mod !== null && (typeof mod === "object" || typeof mod === "function");
}

async function loadModule(file, srcDir) {
  const resolved = path.resolve(file);
  const root = path.resolve(srcDir);
  if (!resolved.startsWith(root + path.sep)) {
    fail("FileNotFound", "student file is outside the source tree");
  }
  if (!fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
    fail("FileNotFound", `student file ${path.basename(resolved)} not found`);
  }
  const format = moduleFormat(resolved);
  try {
    if (format === "module") {
      return await import(pathToFileURL(resolved).href);
    }
    const require = createRequire(pathToFileURL(resolved));
    return require(resolved);
  } catch (err) {
    // Module-load failures are student-code problems (syntax errors,
    // missing deps, throwing top-level code) → ordinary failure, not a
    // config error. Keep the error name so service-side classification
    // treats it like a Python ImportError.
    fail(err && err.name ? err.name : "Error", err && err.message ? err.message : String(err));
  }
}

function resolveExport(mod, name) {
  const candidates = [];
  if (isModuleObject(mod)) {
    // Own properties only: `in` would match Object.prototype members
    // (constructor, toString, …) on plain-object CJS exports.
    if (Object.hasOwn(mod, name)) candidates.push(mod[name]);
    // ESM default-export object: export default { add } → ns.default.add
    if (mod.default && isModuleObject(mod.default) && Object.hasOwn(mod.default, name)) {
      candidates.push(mod.default[name]);
    }
    // module.exports = function add / export default function add
    if (typeof mod === "function" && mod.name === name) candidates.push(mod);
    if (typeof mod.default === "function" && mod.default.name === name) {
      candidates.push(mod.default);
    }
  }
  const callable = candidates.filter((c) => typeof c === "function");
  if (callable.length === 0) {
    fail("MissingFunction", `'${name}' is not exported as a function`);
  }
  // Prefer a direct named export over default-object fallbacks; only
  // callables are candidates so a non-function export cannot shadow one.
  return candidates.find((c) => typeof c === "function");
}

// ---------------------------------------------------------------------------
// Worker main
// ---------------------------------------------------------------------------

async function main() {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    if (size > MAX_SPEC_BYTES) fail("SpecTooLarge", "worker spec too large");
    chunks.push(chunk);
  }
  const raw = Buffer.concat(chunks).toString("utf8");
  // Recover the nonce even when the spec fails to parse so the last-resort
  // marker still matches the harness's expected prefix.
  const earlyNonce = /"nonce"\s*:\s*"([^"]{1,128})"/.exec(raw.slice(0, 65536));
  const fallbackNonce = earlyNonce ? earlyNonce[1] : "";
  let spec;
  try {
    spec = JSON.parse(raw);
  } catch {
    fail("BadSpec", "worker spec is not valid JSON");
  }
  if (!spec || typeof spec !== "object") fail("BadSpec", "worker spec must be an object");
  const nonce = typeof spec.nonce === "string" ? spec.nonce : fallbackNonce;

  // Student code may leave timers/handles pending; exit explicitly once the
  // result line is flushed so the case is not killed at its timeout.
  const emit = (payload) => {
    const line = `${RESULT_MARKER}${nonce} ${JSON.stringify(payload)}\n`;
    let exited = false;
    const done = () => {
      if (!exited) {
        exited = true;
        process.exit(0);
      }
    };
    try {
      process.stdout.write(line, done);
    } catch {
      done();
    }
    setTimeout(done, 250).unref();
  };

  try {
    const file = spec.file;
    const srcDir = spec.src_dir;
    const name = spec.function;
    const argSources = Array.isArray(spec.arguments) ? spec.arguments : [];
    if (typeof file !== "string" || typeof srcDir !== "string" || typeof name !== "string") {
      fail("BadSpec", "worker spec missing file/src_dir/function");
    }
    if (!isSourceExt(file)) fail("BadSpec", "worker file is not a JS source file");

    // Parse literals BEFORE loading student code so a bad argument
    // reports BadLiteral even when the module itself is broken (the
    // same ordering the Java worker uses).
    const args = argSources.map((src) => parseLiteralSource(typeof src === "string" ? src : ""));

    const mod = await loadModule(file, srcDir);
    const fn = resolveExport(mod, name);
    if (typeof fn !== "function") {
      fail("MissingFunction", `'${name}' is not exported as a function`);
    }

    let result;
    try {
      result = fn(...args);
      if (result && typeof result.then === "function") result = await result;
    } catch (err) {
      fail(err && err.name ? err.name : "Error", err && err.message ? err.message : String(err));
    }
    emit({ ok: true, result: encodeResult(result) });
  } catch (err) {
    const type = err instanceof WorkerError ? err.type : err && err.name ? err.name : "Error";
    const message = err && err.message ? err.message : String(err);
    emit({ ok: false, error: { type, message: String(message).slice(0, 2000) } });
  }
}

main().catch((err) => {
  // Last-resort: even a harness bug must emit a parseable marker.
  const line = `${RESULT_MARKER} ${JSON.stringify({ ok: false, error: { type: "ProtocolError", message: String(err && err.message ? err.message : err).slice(0, 500) } })}\n`;
  let exited = false;
  const done = () => {
    if (!exited) {
      exited = true;
      process.exit(0);
    }
  };
  try {
    process.stdout.write(line, done);
  } catch {
    done();
  }
  setTimeout(done, 250).unref();
});
