import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getLearnerAttemptFiles,
  getLearnerAttemptResults,
  listLearnerAttemptAnnotations,
  listLearnerAttempts,
  listLearnerProjects,
  submitLearnerAttempt,
  type LearnerAttempt,
  type LearnerProject,
  type SourceFilesDocument,
  type StudentAnnotation,
  type StudentAttemptResults,
} from "../api/client";
import { FilePicker } from "../components/FilePicker";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { buildSubmissionArchive } from "../lib/submissionArchive";
import { usePageTitle } from "../lib/usePageTitle";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

const ATTEMPT_STATE_CLASS: Record<string, string> = {
  pending: "bg-amber-100 text-amber-800",
  completed: "bg-emerald-100 text-emerald-800",
  failed: "bg-red-100 text-red-800",
  cancelled: "bg-slate-200 text-slate-700",
};

const FAILURE_COPY: Record<string, string> = {
  invalid_source: "The submitted archive could not be read as source code.",
  dependency_resolution:
    "Dependencies for this submission could not be resolved; this attempt did not count against your limit — you can submit again.",
  student_runtime: "Your code raised an error while the tests ran.",
  infrastructure:
    "Grading infrastructure failed; this attempt did not count against your limit — you can submit again.",
};

const FIELD_LABELS: Record<string, string> = {
  arguments: "Arguments",
  stdin: "stdin",
  stdout: "stdout",
  stderr: "stderr",
  exit_code: "Exit code",
  expected_exit_code: "Expected exit code",
  expected: "Expected",
  expected_stdout: "Expected stdout",
  expected_stderr: "Expected stderr",
  actual: "Actual result",
  output: "Output",
  source: "Test source",
};

/** Keys that are case metadata, not instructor-revealed detail fields. */
const CASE_META_KEYS = new Set(["index", "name", "status", "error_code"]);

function renderValue(value: unknown): string {
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2) ?? String(value);
}

function FieldBlock({ label, value }: { label: string; value: unknown }) {
  return (
    <div>
      <p className="font-semibold text-slate-600">{FIELD_LABELS[label] ?? label}</p>
      <pre className="mt-1 max-h-48 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap">
        {renderValue(value)}
      </pre>
    </div>
  );
}

function AttemptResults({
  results,
}: {
  results: StudentAttemptResults;
}) {
  const [openRun, setOpenRun] = useState<number | null>(null);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-4 rounded border border-slate-200 bg-slate-50 px-4 py-3 text-sm">
        <span>
          Automated: <strong>{results.automated_total}</strong>
        </span>
        {results.released ? (
          <>
            <span>
              Manual: <strong>{results.manual_total}</strong>
            </span>
            <span>
              Combined: <strong>{results.combined_total}</strong>
            </span>
            {!results.complete ? (
              <span className="text-amber-700">
                Some criteria are still ungraded.
              </span>
            ) : null}
          </>
        ) : (
          <span className="text-slate-500">
            Final scores and instructor feedback are released after grading.
          </span>
        )}
        {results.released && results.selected_attempt_id === results.attempt_id ? (
          <span className="rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800">
            Best attempt — selected for your grade
          </span>
        ) : results.released && results.selected_attempt_id !== null ? (
          <span className="text-xs text-slate-500">
            Another attempt scored higher and is selected.
          </span>
        ) : null}
      </div>
      {results.tests.length > 0 ? (
        <ul className="space-y-2">
          {results.tests.map((t, i) => {
            const testRecord = t as Record<string, unknown>;
            const topLevelFields = Object.entries(testRecord).filter(
              ([key]) =>
                ![
                  "name",
                  "kind",
                  "points",
                  "status",
                  "score",
                  "passed",
                  "cases",
                ].includes(key),
            );
            const cases = (t.cases ?? []) as Record<string, unknown>[];
            return (
              <li key={i} className="rounded border border-slate-200">
                <button
                  type="button"
                  onClick={() => setOpenRun(openRun === i ? null : i)}
                  className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left text-sm"
                  aria-expanded={openRun === i}
                >
                  <span className="font-medium">{t.name}</span>
                  <span className="text-xs text-slate-600">
                    <span
                      className={`mr-2 rounded px-1.5 py-0.5 font-medium ${
                        t.passed
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-red-100 text-red-800"
                      }`}
                    >
                      {t.passed ? "passed" : "failed"}
                    </span>
                    {t.score}
                    {t.points ? ` / ${t.points}` : ""}
                  </span>
                </button>
                {openRun === i ? (
                  <div className="space-y-2 border-t border-slate-100 px-3 py-2 text-xs">
                    {t.status ? (
                      <p className="text-slate-600">Status: {t.status}</p>
                    ) : null}
                    {topLevelFields.map(([key, value]) => (
                      <FieldBlock key={key} label={key} value={value} />
                    ))}
                    {cases.length > 0 ? (
                      <ul className="space-y-2">
                        {cases.map((c, j) => {
                          const meta = [
                            typeof c.index === "number" ? `Case ${c.index + 1}` : null,
                            typeof c.name === "string" && c.name ? c.name : null,
                            typeof c.status === "string" ? c.status : null,
                            typeof c.error_code === "string" && c.error_code
                              ? c.error_code
                              : null,
                          ].filter(Boolean);
                          const fields = Object.entries(c).filter(
                            ([key]) => !CASE_META_KEYS.has(key),
                          );
                          return (
                            <li
                              key={j}
                              className="rounded bg-slate-50 p-2"
                            >
                              {meta.length > 0 ? (
                                <p className="mb-1 font-semibold text-slate-600">
                                  {meta.join(" · ")}
                                </p>
                              ) : null}
                              <div className="space-y-2">
                                {fields.map(([key, value]) => (
                                  <FieldBlock key={key} label={key} value={value} />
                                ))}
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    ) : null}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {results.manual.length > 0 ? (
        <div className="overflow-x-auto rounded border border-slate-200">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-3 py-2">Criterion</th>
                <th className="px-3 py-2">Score</th>
                <th className="px-3 py-2">Comment</th>
              </tr>
            </thead>
            <tbody>
              {results.manual.map((m) => (
                <tr key={m.stable_key} className="border-t border-slate-100">
                  <td className="px-3 py-2">{m.name}</td>
                  <td className="px-3 py-2">
                    {m.score ?? "—"} / {m.max_points}
                  </td>
                  <td className="px-3 py-2 text-slate-600">{m.comment}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}

function AttemptAnnotations({
  annotations,
}: {
  annotations: StudentAnnotation[];
}) {
  if (annotations.length === 0) return null;
  return (
    <div className="mt-4">
      <h3 className="text-sm font-semibold">Instructor annotations</h3>
      <ul className="mt-2 space-y-2">
        {annotations.map((a) => (
          <li key={a.id} className="rounded border border-slate-200 bg-white p-3 text-sm">
            <p className="font-mono text-xs text-slate-500">{a.file_path}</p>
            <p className="mt-0.5">{a.body}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}

function AttemptFiles({
  courseId,
  projectId,
  attemptId,
}: {
  courseId: string;
  projectId: number;
  attemptId: number;
}) {
  const [files, setFiles] = useState<SourceFilesDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getLearnerAttemptFiles(courseId, projectId, attemptId)
      .then((doc) => {
        if (!cancelled) setFiles(doc);
      })
      .catch((e) => {
        if (!cancelled) setError(errorDetail(e, "Failed to load source files."));
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, projectId, attemptId]);

  if (error) {
    return <p className="mt-3 text-sm text-red-700">{error}</p>;
  }
  if (!files) {
    return <LoadingState label="Loading source files…" />;
  }
  if (files.files.length === 0) {
    return <p className="mt-3 text-sm text-slate-500">No source files available.</p>;
  }
  return (
    <div className="mt-4">
      <h3 className="text-sm font-semibold">Submitted source</h3>
      <ul className="mt-2 space-y-1">
        {files.files.map((f) => (
          <li key={f.path} className="rounded border border-slate-200">
            <button
              type="button"
              onClick={() => setOpen(open === f.path ? null : f.path)}
              className="flex w-full items-center justify-between px-3 py-2 text-left font-mono text-xs hover:bg-slate-50"
              aria-expanded={open === f.path}
            >
              <span>{f.path}</span>
              <span className="text-slate-500">
                {f.text === null ? `${f.size} bytes` : `${f.size} bytes · text`}
              </span>
            </button>
            {open === f.path && f.text !== null ? (
              <pre className="max-h-96 overflow-auto border-t border-slate-100 bg-slate-50 p-3 text-xs leading-5">
                {f.text}
              </pre>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function LearnerCodeProjectPage() {
  usePageTitle("Code project");
  const { courseId, projectId } = useParams<{ courseId: string; projectId: string }>();
  const pid = projectId ? Number(projectId) : NaN;

  const [project, setProject] = useState<LearnerProject | null>(null);
  const [attempts, setAttempts] = useState<LearnerAttempt[] | null>(null);
  const [selectedAttempt, setSelectedAttempt] = useState<number | null>(null);
  const [results, setResults] = useState<{
    attemptId: number;
    data: StudentAttemptResults;
  } | null>(null);
  const [annotations, setAnnotations] = useState<{
    attemptId: number;
    items: StudentAnnotation[];
  } | null>(null);
  const [loadingAttempt, setLoadingAttempt] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [requirements, setRequirements] = useState("");

  const load = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid)) return;
    try {
      const [projects, att] = await Promise.all([
        listLearnerProjects(courseId),
        listLearnerAttempts(courseId, pid),
      ]);
      setProject(projects.find((p) => p.id === pid) ?? null);
      setAttempts(att);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load project."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Tick so the cooldown notice/button state expires without a reload.
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    tick();
    const timer = setInterval(tick, 30_000);
    return () => clearInterval(timer);
  }, []);

  // Load results + annotations for an attempt on explicit selection.
  const loadAttemptDetails = useCallback(
    (attemptId: number) => {
      if (!courseId || !Number.isInteger(pid)) return;
      setLoadingAttempt(attemptId);
      Promise.all([
        getLearnerAttemptResults(courseId, pid, attemptId),
        listLearnerAttemptAnnotations(courseId, pid, attemptId).catch(
          () => [] as StudentAnnotation[],
        ),
      ])
        .then(([res, ann]) => {
          setResults({ attemptId, data: res });
          setAnnotations({ attemptId, items: ann });
        })
        .catch((e) => {
          setError(errorDetail(e, "Failed to load results."));
        })
        .finally(() => {
          setLoadingAttempt((cur) => (cur === attemptId ? null : cur));
        });
    },
    [courseId, pid],
  );

  function selectAttempt(attemptId: number | null) {
    setSelectedAttempt(attemptId);
    if (attemptId !== null) loadAttemptDetails(attemptId);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!courseId || !Number.isInteger(pid) || files.length === 0 || submitting) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const archive = await buildSubmissionArchive(files);
      const attempt = await submitLearnerAttempt(
        courseId,
        pid,
        archive,
        requirements || undefined,
      );
      setFiles([]);
      setRequirements("");
      setSelectedAttempt(attempt.id);
      loadAttemptDetails(attempt.id);
      await load();
    } catch (err) {
      setSubmitError(errorDetail(err, "Submission failed."));
    } finally {
      setSubmitting(false);
    }
  }

  if (error && !project) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!project || !attempts) {
    return <LoadingState label="Loading project…" />;
  }

  const canSubmit = project.published && project.state === "published";
  const cooldownUntil = project.cooldown_until
    ? new Date(project.cooldown_until)
    : null;
  const onCooldown =
    canSubmit &&
    cooldownUntil !== null &&
    now !== null &&
    cooldownUntil.getTime() > now;
  const dueLabel = project.due_at
    ? `Due ${new Date(project.due_at).toLocaleString()}`
    : null;
  const attemptsLabel =
    project.attempt_limit === null
      ? "Unlimited attempts"
      : project.attempts_remaining === 0
        ? `All ${project.attempt_limit} attempt${project.attempt_limit === 1 ? "" : "s"} used`
        : `${project.attempts_remaining} of ${project.attempt_limit} attempt${project.attempt_limit === 1 ? "" : "s"} remaining`;

  return (
    <div className="space-y-8">
      <div>
        <Link
          to={`/learner/courses/${courseId}/code-projects`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← Code projects
        </Link>
        <h1 className="mt-2 text-2xl font-bold">{project.assignment_name}</h1>
        <p className="text-sm text-slate-600">
          {[dueLabel, attemptsLabel].filter(Boolean).join(" · ")}
        </p>
        {onCooldown ? (
          <p className="mt-1 text-sm text-amber-700">
            On cooldown — you can submit again after{" "}
            {cooldownUntil!.toLocaleString()}.
          </p>
        ) : null}
      </div>

      {canSubmit ? (
        <section
          aria-labelledby="submit-heading"
          className="rounded-lg border border-slate-200 bg-white p-6"
        >
          <h2 id="submit-heading" className="text-lg font-semibold">
            Submit your work
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Upload your project files or a zip archive. Multiple files are bundled
            automatically. Results appear below after grading completes and your
            instructor releases them.
          </p>
          <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-3">
            <div>
              <span className="block text-sm font-medium">Source files</span>
              <FilePicker
                multiple
                ariaLabel="Source files or zip archive"
                label="Choose files or zip archive"
                fileName={
                  files.length === 1
                    ? files[0].name
                    : files.length > 1
                      ? `${files.length} files selected`
                      : null
                }
                onChange={setFiles}
                className="mt-1"
              />
            </div>
            <div>
              <label htmlFor="project-requirements" className="block text-sm font-medium">
                Additional Python packages (optional)
              </label>
              <textarea
                id="project-requirements"
                value={requirements}
                onChange={(e) => setRequirements(e.target.value)}
                rows={3}
                className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
                placeholder="List packages, one per line, in pip requirements.txt format"
              />
            </div>
            {submitError ? (
              <p role="alert" className="text-sm text-red-700">
                {submitError}
              </p>
            ) : null}
            <button
              type="submit"
              disabled={files.length === 0 || submitting || onCooldown}
              className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
            >
              {submitting ? "Submitting…" : "Submit"}
            </button>
          </form>
        </section>
      ) : null}

      <section aria-labelledby="attempts-heading" className="space-y-4">
        <h2 id="attempts-heading" className="text-lg font-semibold">
          Your attempts
        </h2>
        {attempts.length === 0 ? (
          <EmptyState
            title="No submissions yet"
            description="Submit your source files above to get started."
          />
        ) : (
          <ul className="space-y-3">
            {attempts.map((a) => (
              <li key={a.id} className="rounded-lg border border-slate-200 bg-white">
                <button
                  type="button"
                  onClick={() =>
                    selectAttempt(selectedAttempt === a.id ? null : a.id)
                  }
                  className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left"
                  aria-expanded={selectedAttempt === a.id}
                >
                  <span className="font-medium">
                    Attempt {a.attempt_number}
                    <span className="ml-2 text-xs font-normal text-slate-500">
                      submitted {new Date(a.submitted_at).toLocaleString()}
                    </span>
                  </span>
                  <span
                    className={`rounded px-2 py-0.5 text-xs font-medium ${ATTEMPT_STATE_CLASS[a.state] ?? "bg-slate-200 text-slate-700"}`}
                  >
                    {a.state}
                    {a.state === "failed" && a.failure_kind
                      ? ` (${a.failure_kind.replaceAll("_", " ")})`
                      : ""}
                  </span>
                </button>
                {selectedAttempt === a.id ? (
                  <div className="border-t border-slate-100 px-4 py-4">
                    {a.state === "failed" && a.failure_kind ? (
                      <div className="mb-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
                        <p>
                          {FAILURE_COPY[a.failure_kind] ??
                            "This attempt could not be graded."}
                        </p>
                        {a.failure_detail ? (
                          <pre className="mt-2 max-h-64 overflow-auto rounded bg-white/70 p-2 text-xs whitespace-pre-wrap text-red-900">
                            {a.failure_detail}
                          </pre>
                        ) : null}
                      </div>
                    ) : null}
                    {results?.attemptId === a.id ? (
                      <>
                        <AttemptResults results={results.data} />
                        {results.data.released ? (
                          <>
                            <AttemptAnnotations
                              annotations={
                                annotations?.attemptId === a.id ? annotations.items : []
                              }
                            />
                            <AttemptFiles
                              courseId={courseId!}
                              projectId={pid}
                              attemptId={a.id}
                            />
                          </>
                        ) : null}
                      </>
                    ) : loadingAttempt === a.id ? (
                      <LoadingState label="Loading results…" />
                    ) : null}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
