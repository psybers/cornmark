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

function ContainerSection({ container }: { container: AttemptDebugContainer }) {
  const inspect = inspectOf(container);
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
          <LogBlock label="stdout" text={container.stdout} />
          <LogBlock label="stderr" text={container.stderr} />
          {!container.stdout && !container.stderr ? (
            <p className="text-xs text-slate-500">No log output captured.</p>
          ) : null}
        </div>
      </details>
      {inspect ? (
        <p className="border-t border-slate-100 px-3 py-1.5 text-xs text-slate-500">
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
              Sandbox debug — attempt {attemptId}
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              Runner diagnostics for the most recent execution of this attempt. Log output
              may contain student code; staff only.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded bg-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-300"
          >
            Close
          </button>
        </div>

        {error ? (
          <p role="alert" className="mt-4 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {error}
          </p>
        ) : null}
        {notFound ? (
          <p className="mt-4 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
            No sandbox debug record is available for this attempt. Records are captured for
            runs executed after this feature shipped and expire after the runner&apos;s
            retention window.
          </p>
        ) : null}
        {!debug && !error && !notFound ? <LoadingState label="Loading debug info…" /> : null}

        {debug ? (
          <div className="mt-4 space-y-4">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs text-slate-500">status</dt>
                <dd className="font-medium">{debug.status}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">kind</dt>
                <dd>{debug.kind}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">python</dt>
                <dd>{debug.python_version}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">runtime</dt>
                <dd>{debug.runtime ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">image</dt>
                <dd
                  className="truncate font-mono text-xs"
                  title={debug.image ?? undefined}
                >
                  {debug.image ?? "—"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">recorded</dt>
                <dd>{debug.recorded_at}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">package</dt>
                <dd>{debug.package_seconds != null ? `${debug.package_seconds}s` : "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">execution</dt>
                <dd>{debug.execution_seconds != null ? `${debug.execution_seconds}s` : "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">total</dt>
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
              <p className="text-sm text-slate-500">
                No containers were launched for this run (failed before sandbox start).
              </p>
            ) : (
              <ul className="space-y-2">
                {debug.containers.map((container, index) => (
                  <ContainerSection
                    key={`${container.stage}-${container.name}-${index}`}
                    container={container}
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
