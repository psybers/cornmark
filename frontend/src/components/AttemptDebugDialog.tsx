import { useEffect, useRef, useState } from "react";

import {
  ApiError,
  getAttemptDebug,
  type AttemptDebug,
  type AttemptDebugContainer,
} from "../api/client";
import { LoadingState } from "./states";

interface InspectInfo {
  runtime?: string | null;
  memory?: number | null;
  nano_cpus?: number | null;
  pids_limit?: number | null;
  network_mode?: string | null;
  exit_code?: number | null;
}

function inspectOf(container: AttemptDebugContainer): InspectInfo | null {
  return container.inspect && typeof container.inspect === "object"
    ? (container.inspect as InspectInfo)
    : null;
}

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : fallback;
}

function formatLogText(text: string): string {
  // The exec stage's stdout is the harness's single JSON result
  // document; render it indented so it's readable in the log block.
  // Anything that isn't wholly one JSON value stays verbatim.
  const trimmed = text.trim();
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return text;
  try {
    return JSON.stringify(JSON.parse(trimmed), null, 2);
  } catch {
    return text;
  }
}

function LogBlock({ label, text }: { label: string; text: string }) {
  if (!text) return null;
  return (
    <div>
      <p className="font-semibold text-slate-600">{label}</p>
      <pre className="mt-1 max-h-64 overflow-auto rounded bg-slate-50 p-2 text-xs whitespace-pre-wrap">
        {formatLogText(text)}
      </pre>
    </div>
  );
}

// --- Harness result report ---------------------------------------------
// The exec stage's stdout is the in-sandbox harness's result document.
// Render it as a structured report instead of raw JSON: per-test
// invocation outcomes, return values, and bounded student output.

interface HarnessWorker {
  ok?: boolean;
  result?: unknown;
  error?: { type?: string; message?: string };
}

interface HarnessOutcome {
  exit_code?: number | null;
  timed_out?: boolean;
  output_exceeded?: boolean;
  spawn_error?: string | null;
  truncated?: boolean;
  stdout?: string;
  stderr?: string;
  worker?: HarnessWorker;
  arguments?: string[];
  args?: string[];
  stdin?: string;
}

interface HarnessTest extends HarnessOutcome {
  id?: string;
  kind?: string;
  file?: string;
  entrypoint?: string;
  target_function?: string;
  error?: string;
  cases?: HarnessOutcome[];
}

interface HarnessDoc {
  ok?: boolean;
  tests?: HarnessTest[];
}

function parseHarnessDoc(text: string): HarnessDoc | null {
  const trimmed = text.trim();
  if (!trimmed.startsWith("{")) return null;
  try {
    const doc = JSON.parse(trimmed) as HarnessDoc;
    if (doc && typeof doc === "object" && Array.isArray(doc.tests)) return doc;
  } catch {
    // Not the harness document — fall back to the raw log block.
  }
  return null;
}

function clipReport(text: string, limit = 300): string {
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
}

function renderEncoded(node: unknown, depth = 0): string {
  // Render a literals-encoded value ({t, v}) like its Python repr.
  if (depth > 8) return "…";
  if (node === null || typeof node !== "object") {
    return clipReport(JSON.stringify(node) ?? "…");
  }
  const { t, v } = node as { t?: unknown; v?: unknown };
  const items = (list: unknown): string =>
    Array.isArray(list) ? list.map((i) => renderEncoded(i, depth + 1)).join(", ") : "?";
  switch (t) {
    case "none":
      return "None";
    case "bool":
      return v ? "True" : "False";
    case "int":
    case "float":
      return String(v);
    case "str":
      return clipReport(JSON.stringify(v) ?? "…");
    case "bytes":
      return clipReport(renderBytes(v));
    case "complex":
      return clipReport(String(v));
    case "list":
      return clipReport(`[${items(v)}]`);
    case "tuple":
      return clipReport(`(${items(v)})`);
    case "set":
      return clipReport(`{${items(v)}}`);
    case "dict": {
      const pairs = Array.isArray(v) ? v : [];
      const body = pairs
        .map((pair) => {
          if (!Array.isArray(pair) || pair.length !== 2) return "?";
          return `${renderEncoded(pair[0], depth + 1)}: ${renderEncoded(pair[1], depth + 1)}`;
        })
        .join(", ");
      return clipReport(`{${body}}`);
    }
    default:
      return clipReport(JSON.stringify(node) ?? "…");
  }
}

function renderBytes(b64: unknown): string {
  try {
    const bin = atob(String(b64));
    const escaped = Array.from(bin)
      .map((ch) => {
        const c = ch.charCodeAt(0);
        return c >= 32 && c < 127 ? ch : `\\x${c.toString(16).padStart(2, "0")}`;
      })
      .join("");
    return `b"${escaped}"`;
  } catch {
    return "bytes";
  }
}

function OutcomeFlags({ outcome }: { outcome: HarnessOutcome }) {
  const flags: string[] = [];
  if (outcome.timed_out) flags.push("timed out");
  if (outcome.output_exceeded) flags.push("output limit exceeded");
  if (outcome.spawn_error) flags.push(`spawn error: ${outcome.spawn_error}`);
  if (outcome.truncated) flags.push("output truncated");
  if (flags.length === 0 && outcome.exit_code == null && !outcome.worker) {
    flags.push("no exit code");
  }
  if (flags.length === 0) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {flags.map((flag) => (
        <span
          key={flag}
          className="rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-800"
        >
          {flag}
        </span>
      ))}
    </span>
  );
}

function OutcomeOutput({ outcome }: { outcome: HarnessOutcome }) {
  const stdout = outcome.stdout ?? "";
  const stderr = outcome.stderr ?? "";
  if (!stdout && !stderr) return null;
  return (
    <div className="mt-1 space-y-1">
      <LogBlock label="stdout" text={stdout} />
      <LogBlock label="stderr" text={stderr} />
    </div>
  );
}

function callLabel(
  test: HarnessTest,
  outcome: HarnessOutcome,
  language: string,
): string | null {
  if (test.target_function) {
    return `${test.target_function}(${(outcome.arguments ?? []).join(", ")})`;
  }
  if (test.entrypoint) {
    const argv = (outcome.args ?? []).join(" ");
    const runner = language ? `${language} ` : "";
    return `${runner}${test.entrypoint}${argv ? ` ${argv}` : ""}`;
  }
  return null;
}

function HarnessCaseView({
  index,
  outcome,
  test,
  language,
}: {
  index: number;
  outcome: HarnessOutcome;
  test: HarnessTest;
  language: string;
}) {
  const worker = outcome.worker;
  const label = callLabel(test, outcome, language);
  return (
    <li className="rounded border border-slate-200 px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="font-medium">case {index}</span>
        {label ? (
          <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs">
            {label}
          </code>
        ) : null}
        {outcome.exit_code != null ? (
          <span className="text-xs text-slate-600">exit {outcome.exit_code}</span>
        ) : null}
        <OutcomeFlags outcome={outcome} />
        {worker?.ok ? (
          <span className="font-mono text-xs text-slate-700">
            = {renderEncoded(worker.result)}
          </span>
        ) : worker ? (
          <span className="text-xs text-red-700">
            error {worker.error?.type ?? "?"}: {worker.error?.message ?? ""}
          </span>
        ) : null}
      </div>
      {outcome.stdin ? (
        <p className="mt-1 font-mono text-xs text-slate-600">
          stdin: {clipReport(outcome.stdin, 200)}
        </p>
      ) : null}
      <OutcomeOutput outcome={outcome} />
    </li>
  );
}

function HarnessTestView({ test, language }: { test: HarnessTest; language: string }) {
  const location = test.file ?? test.entrypoint;
  return (
    <li className="rounded border border-slate-200">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-sm">
        <span className="font-medium">
          {test.id ?? "?"} <span className="font-normal text-slate-600">({test.kind ?? "?"})</span>
        </span>
        {location ? <span className="font-mono text-xs text-slate-600">{location}</span> : null}
      </div>
      {test.error ? (
        <p className="border-t border-slate-100 px-3 py-2 text-xs text-red-700">
          harness error: {test.error}
        </p>
      ) : null}
      {test.cases && test.cases.length > 0 ? (
        <ul className="space-y-2 border-t border-slate-100 px-3 py-2">
          {test.cases.map((outcome, index) => (
            <HarnessCaseView key={index} index={index} outcome={outcome} test={test} language={language} />
          ))}
        </ul>
      ) : test.cases ? null : (
        // unit_test outcomes live on the test entry itself.
        <div className="border-t border-slate-100 px-3 py-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
            {test.exit_code != null ? (
              <span className="text-xs text-slate-600">exit {test.exit_code}</span>
            ) : null}
            <OutcomeFlags outcome={test} />
          </div>
          <OutcomeOutput outcome={test} />
        </div>
      )}
    </li>
  );
}

function HarnessReport({ doc, language }: { doc: HarnessDoc; language: string }) {
  const tests = doc.tests ?? [];
  if (tests.length === 0) {
    return <p className="text-xs text-slate-600">Harness report contains no tests.</p>;
  }
  return (
    <div>
      <p className="mb-1 text-xs font-semibold text-slate-600">
        Harness result — {tests.length} test{tests.length === 1 ? "" : "s"}
      </p>
      <ul className="space-y-2">
        {tests.map((test, index) => (
          <HarnessTestView key={`${test.id ?? "?"}-${index}`} test={test} language={language} />
        ))}
      </ul>
    </div>
  );
}

function ContainerSection({
  container,
  language,
}: {
  container: AttemptDebugContainer;
  language: string;
}) {
  const inspect = inspectOf(container);
  const stdoutDoc =
    container.stage === "exec" ? parseHarnessDoc(container.stdout) : null;
  return (
    <li className="rounded border border-slate-200">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-sm">
        <span className="font-medium capitalize">{container.stage} stage</span>
        <span
          className={`rounded px-1.5 py-0.5 text-xs font-medium ${
            container.exit_code === 0 && !container.timed_out
              ? "bg-emerald-100 text-emerald-800"
              : "bg-red-100 text-red-800"
          }`}
        >
          {container.timed_out ? "timed out" : `exit ${container.exit_code ?? "?"}`}
        </span>
        <span className="text-xs text-slate-600">
          {container.duration_seconds.toFixed(2)}s
          {inspect?.runtime ? ` · ${inspect.runtime}` : ""}
          {inspect?.network_mode ? ` · net ${inspect.network_mode}` : ""}
        </span>
      </div>
      <details className="border-t border-slate-100 px-3 py-2">
        <summary className="cursor-pointer text-xs font-medium text-sky-700">
          Container logs
        </summary>
        <div className="mt-2 space-y-2">
          {stdoutDoc ? (
            <HarnessReport doc={stdoutDoc} language={language} />
          ) : (
            <LogBlock label="stdout" text={container.stdout} />
          )}
          <LogBlock label="stderr" text={container.stderr} />
          {!container.stdout && !container.stderr ? (
            <p className="text-xs text-slate-600">No log output captured.</p>
          ) : null}
        </div>
      </details>
      {inspect ? (
        <p className="border-t border-slate-100 px-3 py-1.5 text-xs text-slate-600">
          limits: memory {inspect.memory ?? "?"} B · cpus{" "}
          {inspect.nano_cpus != null ? inspect.nano_cpus / 1e9 : "?"} · pids{" "}
          {inspect.pids_limit ?? "?"}
        </p>
      ) : null}
    </li>
  );
}

/**
 * Modal panel showing the isolated runner's sandbox debug record for one
 * code-project attempt (staff-only endpoint; logs may contain student
 * code output). Fetches on open; 404 renders a "no record" notice.
 */
export function AttemptDebugDialog({
  courseId,
  projectId,
  attemptId,
  onClose,
}: {
  courseId: string;
  projectId: number;
  attemptId: number;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const [debug, setDebug] = useState<AttemptDebug | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getAttemptDebug(courseId, projectId, attemptId)
      .then((record) => {
        if (!cancelled) setDebug(record);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 404) {
          setNotFound(true);
        } else {
          setError(errorDetail(e, "Failed to load sandbox debug info."));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, projectId, attemptId]);

  // Dialog focus management: move focus inside on mount, trap Tab, close
  // on Escape, and restore focus to the opener on unmount.
  useEffect(() => {
    openerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dialog = dialogRef.current;
    const focusables = () =>
      dialog
        ? Array.from(
            dialog.querySelectorAll<HTMLElement>(
              'button, [href], input, select, textarea, summary, [tabindex]:not([tabindex="-1"])',
            ),
          ).filter((el) => !el.hasAttribute("disabled"))
        : [];
    focusables()[0]?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key !== "Tab" || !dialog) return;
      const items = focusables();
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey) {
        if (active === first || !dialog.contains(active)) {
          e.preventDefault();
          last.focus();
        }
      } else if (active === last || !dialog.contains(active)) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      openerRef.current?.focus();
      openerRef.current = null;
    };
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="attempt-debug-title"
        className="max-h-[85vh] w-full max-w-3xl overflow-auto rounded-lg bg-white p-6 shadow-xl"
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 id="attempt-debug-title" className="text-lg font-semibold">
              Debug — attempt {attemptId}
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Runner diagnostics for the most recent execution of this attempt. Log output
              may contain student code; staff only.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close debug dialog"
            className="rounded px-1.5 py-0.5 text-sm leading-none text-slate-600 hover:bg-slate-100 hover:text-slate-700"
          >
            ×
          </button>
        </div>

        {error ? (
          <p role="alert" className="mt-4 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {error}
          </p>
        ) : null}
        {notFound ? (
          <p className="mt-4 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
            No debug record is available for this attempt. Records are captured for
            runs executed after this feature shipped and expire after the runner&apos;s
            retention window.
          </p>
        ) : null}
        {!debug && !error && !notFound ? <LoadingState label="Loading debug info…" /> : null}

        {debug ? (
          <div className="mt-4 space-y-4">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs text-slate-600">status</dt>
                <dd className="font-medium">{debug.status}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">kind</dt>
                <dd>{debug.kind}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">language</dt>
                <dd>
                  {debug.language ?? "—"}
                  {debug.runtime_version ? ` ${debug.runtime_version}` : ""}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">runtime</dt>
                <dd>{debug.runtime ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">image</dt>
                <dd
                  className="truncate font-mono text-xs"
                  title={debug.image ?? undefined}
                >
                  {debug.image ?? "—"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">recorded</dt>
                <dd>{debug.recorded_at}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">package</dt>
                <dd>{debug.package_seconds != null ? `${debug.package_seconds}s` : "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">execution</dt>
                <dd>{debug.execution_seconds != null ? `${debug.execution_seconds}s` : "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-600">total</dt>
                <dd>{debug.total_seconds != null ? `${debug.total_seconds}s` : "—"}</dd>
              </div>
            </dl>
            {debug.error ? (
              <p className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
                {String((debug.error as { code?: unknown }).code ?? "error")}:{" "}
                {String((debug.error as { message?: unknown }).message ?? "")}
              </p>
            ) : null}
            {debug.resolved_requirements ? (
              <details className="text-sm">
                <summary className="cursor-pointer text-sky-700">
                  Resolved requirements
                </summary>
                <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-50 p-3 text-xs whitespace-pre-wrap">
                  {debug.resolved_requirements}
                </pre>
              </details>
            ) : null}
            {debug.containers.length === 0 ? (
              <p className="text-sm text-slate-600">
                No containers were launched for this run (failed before sandbox start).
              </p>
            ) : (
              <ul className="space-y-2">
                {debug.containers.map((container, index) => (
                  <ContainerSection
                    key={`${container.stage}-${container.name}-${index}`}
                    container={container}
                    language={debug.language ?? ""}
                  />
                ))}
              </ul>
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}
