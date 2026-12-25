import { useEffect, useMemo, useState } from "react";

import {
  assessmentPackageExportDownloadUrl,
  createAssessmentPackageExport,
  getAssessmentPackageExport,
  getAssessmentPackageImport,
  listAllAssignments,
  listExportableAssessments,
  packageSummary,
  stageAssessmentPackageImport,
  startAssessmentPackageImport,
  type Assignment,
  type ExportableAssessment,
  type PackageArtifact,
} from "../api/client";
import { formatPoints } from "../lib/points";
import { canCreateLocalAssignmentInCourse, type DuplicationCourseRow } from "../lib/duplication";
import { ScrollRegion } from "./ScrollRegion";
import { Button } from "./Button";
import { InlineError, LoadingState } from "./states";
import { ModalDialog } from "./ModalDialog";

const ACTIVE_JOB_STATUSES = new Set(["pending", "running"]);

function errorMessage(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback;
}

function configured(assignment: Assignment): boolean {
  return (
    assignment.has_template ||
    assignment.has_batches ||
    assignment.has_confirmed_matches ||
    assignment.has_outline ||
    assignment.has_grades ||
    assignment.has_code_project ||
    assignment.has_pdf_assignment ||
    assignment.has_quiz
  );
}

function kindLabel(kind: ExportableAssessment["kind"]): string {
  return {
    exam: "Exam",
    pdf_assignment: "Assignment",
    quiz: "Quiz",
    code_project: "Code project",
  }[kind];
}

function summaryCounts(counts: Record<string, number>): string {
  const labels: Record<string, string> = {
    questions: "questions",
    template_versions: "template versions",
    images: "images",
    tests: "tests",
    manual_criteria: "manual criteria",
  };
  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .map(([key, count]) => `${count} ${labels[key] ?? key.replaceAll("_", " ")}`)
    .join(", ");
}

function usePackagePolling(
  artifact: PackageArtifact | null,
  refresh: (id: number) => Promise<PackageArtifact>,
  onArtifact: (artifact: PackageArtifact) => void,
) {
  useEffect(() => {
    if (!artifact?.job || !ACTIVE_JOB_STATUSES.has(artifact.job.status)) return;
    const timer = window.setInterval(() => {
      refresh(artifact.id)
        .then(onArtifact)
        .catch(() => {
          // Polling failure is surfaced by the explicit retry/status UI.
        });
    }, 1500);
    return () => window.clearInterval(timer);
  }, [artifact, refresh, onArtifact]);
}

export function CoursePackageExportDialog({
  courseId,
  initialRefs,
  onClose,
}: {
  courseId: string;
  /** Optional fixed single-assessment export selection. */
  initialRefs?: ExportableAssessment[];
  onClose: () => void;
}) {
  const [rows, setRows] = useState<ExportableAssessment[] | null>(initialRefs ?? null);
  const [selected, setSelected] = useState<Set<string>>(() =>
    new Set((initialRefs ?? []).map((row) => `${row.kind}:${row.id}`)),
  );
  const [includeSettings, setIncludeSettings] = useState(true);
  const [artifact, setArtifact] = useState<PackageArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!initialRefs);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (initialRefs) return;
    let cancelled = false;
    listExportableAssessments(courseId)
      .then((result) => {
        if (cancelled) return;
        setRows(result);
        setSelected(new Set(result.map((row) => `${row.kind}:${row.id}`)));
        setLoading(false);
      })
      .catch((e) => {
        if (!cancelled) {
          setError(errorMessage(e, "Failed to load exportable assessments."));
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, initialRefs]);

  usePackagePolling(
    artifact,
    (id) => getAssessmentPackageExport(courseId, id),
    setArtifact,
  );

  const selectedRows = useMemo(
    () => (rows ?? []).filter((row) => selected.has(`${row.kind}:${row.id}`)),
    [rows, selected],
  );
  const active = artifact?.job != null && ACTIVE_JOB_STATUSES.has(artifact.job.status);
  const failed = artifact?.job?.status === "failed";

  async function submit() {
    if (!rows || selectedRows.length === 0) return;
    setSubmitting(true);
    setError(null);
    try {
      const created = await createAssessmentPackageExport(courseId, {
        assessments: selectedRows.map((row) => ({ kind: row.kind, id: row.id })),
        include_settings: includeSettings,
      });
      setArtifact(created.artifact);
    } catch (e) {
      setError(errorMessage(e, "Failed to start the export."));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog ariaLabelledBy="course-package-export-heading" onClose={onClose} className="w-full max-w-3xl">
      <h2 id="course-package-export-heading" className="text-lg font-semibold">
        Export assessment package
      </h2>
      <p className="mt-2 text-sm text-slate-700">
        The package contains assessment structure, answer keys, templates, tests, and
        images. It never contains students, submissions, attempts, grades, roster data,
        or course membership.
      </p>
      {error ? <InlineError panel className="mt-3">{error}</InlineError> : null}
      {loading ? (
        <div className="mt-4"><LoadingState label="Loading assessments…" /></div>
      ) : artifact ? (
        <div className="mt-4 rounded border border-slate-200 bg-slate-50 p-4" role="status">
          {active ? (
            <p className="text-sm text-sky-700">
              Preparing package… {artifact.job.completed_items}/{artifact.job.total_items}
            </p>
          ) : failed ? (
            <InlineError>Export failed{artifact.job.error ? `: ${artifact.job.error}` : "."}</InlineError>
          ) : artifact.download_ready ? (
            <>
              <p className="text-sm font-medium text-emerald-800">Package is ready.</p>
              <p className="mt-1 text-sm text-slate-700">
                Download it within 24 hours. Treat the file as sensitive assessment material.
              </p>
              <div className="mt-3">
                <a
                  href={assessmentPackageExportDownloadUrl(courseId, artifact.id)}
                  download
                  className="inline-flex min-h-11 items-center justify-center rounded bg-sky-700 px-4 py-2 font-medium text-white hover:bg-sky-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-700"
                >
                  Download package
                </a>
              </div>
            </>
          ) : (
            <p className="text-sm text-slate-700">This export is no longer available.</p>
          )}
        </div>
      ) : (
        <form
          className="mt-4 space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <fieldset>
            <legend className="text-sm font-medium">Assessments to export</legend>
            {!rows || rows.length === 0 ? (
              <p className="mt-2 text-sm text-slate-600">No configured assessments are available to export.</p>
            ) : (
              <ScrollRegion label="Assessments to export" className="mt-2 max-h-72 overflow-y-auto rounded border border-slate-200">
                <table className="w-full text-left text-sm tabular-nums">
                  <thead className="bg-slate-50">
                    <tr>
                      <th scope="col" className="px-3 py-2 font-semibold">Export</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Name</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Type</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Points</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => {
                      const key = `${row.kind}:${row.id}`;
                      return (
                        <tr key={key} className="border-t border-slate-100">
                          <td className="px-3 py-2">
                            <input
                              type="checkbox"
                              aria-label={`Export ${row.name}`}
                              checked={selected.has(key)}
                              disabled={Boolean(initialRefs)}
                              onChange={(event) => {
                                setSelected((previous) => {
                                  const next = new Set(previous);
                                  if (event.target.checked) next.add(key);
                                  else next.delete(key);
                                  return next;
                                });
                              }}
                            />
                          </td>
                          <td className="px-3 py-2">{row.name}</td>
                          <td className="px-3 py-2">{kindLabel(row.kind)}</td>
                          <td className="px-3 py-2">{formatPoints(row.points_possible)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </ScrollRegion>
            )}
          </fieldset>
          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={includeSettings}
              onChange={(event) => setIncludeSettings(event.target.checked)}
            />
            <span>
              <span className="font-medium">Include availability and policy settings</span>
              <span className="block text-xs text-slate-600">
                Open/due overrides, late-submission, attempt, group, and regrade-policy settings.
                Structural settings and assessment content are always included.
              </span>
            </span>
          </label>
          <div className="flex justify-end gap-3">
            <Button variant="secondary" size="lg" type="button" onClick={onClose}>Cancel</Button>
            <Button variant="primary" size="lg" type="submit" disabled={submitting || selectedRows.length === 0}>
              {submitting ? "Starting…" : "Export package"}
            </Button>
          </div>
        </form>
      )}
      {artifact ? (
        <div className="mt-4 flex justify-end">
          <Button variant="secondary" size="lg" type="button" onClick={onClose}>Close</Button>
        </div>
      ) : null}
    </ModalDialog>
  );
}

export function CoursePackageImportDialog({
  courseId,
  canCreateNew,
  canApplyTeachingDefaults,
  allowedKinds,
  targetCourses,
  onClose,
  onComplete,
  onSwitchToCopy,
}: {
  courseId: string;
  canCreateNew: boolean;
  /** Whether the requester is an instructor in the fixed target course. */
  canApplyTeachingDefaults?: boolean;
  /** When omitted, all package assessment kinds are importable. */
  allowedKinds?: Set<ExportableAssessment["kind"]>;
  /** Staff target courses for the duplicate-dialog import workflow. */
  targetCourses?: DuplicationCourseRow[];
  onClose: () => void;
  onComplete: () => void;
  onSwitchToCopy?: () => void;
}) {
  const [targetCourseId, setTargetCourseId] = useState(courseId);
  const [assignmentCache, setAssignmentCache] = useState<Record<string, Assignment[]>>({});
  const [file, setFile] = useState<File | null>(null);
  const [artifact, setArtifact] = useState<PackageArtifact | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [targets, setTargets] = useState<Record<string, string>>({});
  const [applyDefaults, setApplyDefaults] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (assignmentCache[targetCourseId]) return;
    let cancelled = false;
    listAllAssignments(targetCourseId)
      .then((rows) => {
        if (!cancelled) {
          setAssignmentCache((previous) => ({ ...previous, [targetCourseId]: rows }));
        }
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e, "Failed to load target assignments."));
      });
    return () => {
      cancelled = true;
    };
  }, [targetCourseId, assignmentCache]);

  usePackagePolling(
    artifact,
    (id) => getAssessmentPackageImport(targetCourseId, id),
    setArtifact,
  );

  const summary = artifact ? packageSummary(artifact) : null;
  const compatibleRows = (summary?.assessments ?? []).filter(
    (row) => !allowedKinds || allowedKinds.has(row.kind),
  );
  const skippedRows = (summary?.assessments ?? []).filter(
    (row) => allowedKinds && !allowedKinds.has(row.kind),
  );
  const targetAssignments = assignmentCache[targetCourseId] ?? null;
  const cleanAssignments = (targetAssignments ?? []).filter((assignment) => !configured(assignment));
  const targetCourse = targetCourses?.find((row) => row.id === targetCourseId);
  const resolvedCanCreateNew = targetCourses
    ? canCreateLocalAssignmentInCourse(targetCourse)
    : canCreateNew;
  // Teaching defaults write instructor-owned course settings, so the control
  // is disabled for TA targets instead of failing with a predictable 403.
  const instructorInTarget = targetCourses
    ? targetCourse?.role === "instructor"
    : Boolean(canApplyTeachingDefaults);
  const effectiveApplyDefaults = applyDefaults && instructorInTarget;
  const active = artifact?.job != null && ACTIVE_JOB_STATUSES.has(artifact.job.status);
  const importStarted = artifact?.job != null && artifact.job.total_items > 0 && artifact.import_results.length > 0;

  async function upload() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const staged = await stageAssessmentPackageImport(targetCourseId, file);
      const stagedSummary = packageSummary(staged);
      const visible = (stagedSummary?.assessments ?? []).filter(
        (row) => !allowedKinds || allowedKinds.has(row.kind),
      );
      setArtifact(staged);
      setSelected(new Set(visible.map((row) => row.key)));
      const initialTargets: Record<string, string> = {};
      for (const row of visible) {
        const exact = cleanAssignments.find((assignment) => assignment.name === row.name);
        initialTargets[row.key] = exact ? String(exact.id) : resolvedCanCreateNew ? "new" : "";
      }
      setTargets(initialTargets);
    } catch (e) {
      setError(errorMessage(e, "Failed to inspect the package."));
    } finally {
      setBusy(false);
    }
  }

  async function start() {
    if (!artifact || !summary) return;
    const selections = compatibleRows
      .filter((row) => selected.has(row.key))
      .map((row) => {
        const target = targets[row.key] ?? "";
        return target === "new"
          ? { assessment_key: row.key, create_new: true }
          : { assessment_key: row.key, target_assignment_id: Number(target) };
      });
    if (selections.length === 0) {
      setError("Select at least one assessment to import.");
      return;
    }
    if (selections.some((selection) => !selection.create_new && !selection.target_assignment_id)) {
      setError("Choose a target assignment for every selected assessment.");
      return;
    }
    const usedTargets = selections
      .map((selection) => selection.target_assignment_id)
      .filter((id): id is number => typeof id === "number");
    if (new Set(usedTargets).size !== usedTargets.length) {
      setError("Each selected assessment needs a different target assignment.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const started = await startAssessmentPackageImport(targetCourseId, artifact.id, {
        selections,
        apply_teaching_defaults: effectiveApplyDefaults,
      });
      setArtifact(started);
    } catch (e) {
      setError(errorMessage(e, "Failed to start the import."));
    } finally {
      setBusy(false);
    }
  }

  const terminal = artifact?.job != null && !ACTIVE_JOB_STATUSES.has(artifact.job.status);

  useEffect(() => {
    if (terminal && artifact?.job.status !== "pending") onComplete();
  }, [terminal, artifact?.job?.status, onComplete]);

  return (
    <ModalDialog ariaLabelledBy="course-package-import-heading" onClose={onClose} className="w-full max-w-5xl">
      <h2 id="course-package-import-heading" className="text-lg font-semibold">
        Import assessment package
      </h2>
      {error ? <InlineError panel className="mt-3">{error}</InlineError> : null}
      {targetCourses && targetCourses.length > 0 ? (
        <div className="mt-4">
          <label htmlFor="package-import-target-course" className="block text-sm font-medium">
            Target course
          </label>
          <select
            id="package-import-target-course"
            value={targetCourseId}
            disabled={artifact !== null}
            onChange={(event) => {
              setTargetCourseId(event.target.value);
              setArtifact(null);
              setSelected(new Set());
              setTargets({});
              setError(null);
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            {targetCourses.map((course) => (
              <option key={course.id} value={course.id}>{course.name}</option>
            ))}
          </select>
        </div>
      ) : null}
      {onSwitchToCopy && !artifact ? (
        <div className="mt-3">
          <Button variant="text" size="sm" type="button" onClick={onSwitchToCopy}>
            Copy from one of my courses instead
          </Button>
        </div>
      ) : null}

      {!artifact ? (
        <form
          className="mt-4 space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void upload();
          }}
        >
          <div>
            <label htmlFor="assessment-package-file" className="block text-sm font-medium">
              CornMark package file
            </label>
            <input
              id="assessment-package-file"
              type="file"
              accept=".zip,.cornmark.zip,application/zip"
              required
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              className="mt-1 block w-full text-sm file:mr-3 file:rounded file:border-0 file:bg-sky-700 file:px-3 file:py-2 file:text-white"
            />
            <p className="mt-1 text-xs text-slate-600">
              Choose a .cornmark.zip package exported from CornMark. The file is inspected before anything is imported.
            </p>
          </div>
          <div className="flex justify-end gap-3">
            <Button variant="secondary" size="lg" type="button" onClick={onClose}>Cancel</Button>
            <Button variant="primary" size="lg" type="submit" disabled={!file || busy || targetAssignments === null}>
              {busy ? "Inspecting…" : targetAssignments === null ? "Loading targets…" : "Inspect package"}
            </Button>
          </div>
        </form>
      ) : importStarted ? (
        <div className="mt-4 space-y-4">
          <div role="status" className="rounded border border-slate-200 bg-slate-50 p-3 text-sm">
            {active ? (
              <p className="text-sky-700">
                Importing… {artifact.job.completed_items}/{artifact.job.total_items} assessments processed.
              </p>
            ) : artifact.job.status === "succeeded" ? (
              <p className="font-medium text-emerald-800">Import completed successfully.</p>
            ) : artifact.job.status === "failed" ? (
              <p className="font-medium text-amber-800">
                Import finished with one or more failures. Successful assessments remain imported.
              </p>
            ) : (
              <p className="text-slate-700">Import was cancelled.</p>
            )}
          </div>
          <ScrollRegion label="Import results" className="overflow-x-auto rounded border border-slate-200">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className="px-3 py-2 font-semibold">Assessment</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Type</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Outcome</th>
                </tr>
              </thead>
              <tbody>
                {artifact.import_results.map((result) => (
                  <tr key={result.assessment_key} className="border-t border-slate-100">
                    <td className="px-3 py-2">{result.assessment_name}</td>
                    <td className="px-3 py-2">{kindLabel(result.assessment_kind as ExportableAssessment["kind"])}</td>
                    <td className="px-3 py-2">
                      {result.status === "succeeded" ? (
                        <span className="text-emerald-700">Imported as an unpublished draft</span>
                      ) : result.status === "failed" ? (
                        <span className="text-red-700">Failed{result.error ? `: ${result.error}` : ""}</span>
                      ) : (
                        <span className="text-slate-600">{result.status}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollRegion>
          <div className="flex justify-end">
            <Button variant="primary" size="lg" type="button" onClick={onClose}>Close</Button>
          </div>
        </div>
      ) : (
        <form
          className="mt-4 space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void start();
          }}
        >
          <p className="text-sm text-slate-700">
            Review the package contents and choose a target for each assessment. Imports always create unpublished drafts.
          </p>
          {skippedRows.length > 0 ? (
            <p className="rounded bg-amber-50 px-3 py-2 text-sm text-amber-900">
              {skippedRows.length} assessment{skippedRows.length === 1 ? " is" : "s are"} hidden because {skippedRows.length === 1 ? "its type does" : "their types do"} not match this import workflow.
            </p>
          ) : null}
          <ScrollRegion label="Package assessments and target assignments" className="overflow-x-auto rounded border border-slate-200">
            <table className="w-full min-w-[48rem] text-left text-sm tabular-nums">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className="px-3 py-2 font-semibold">Import</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Assessment</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Type</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Contents</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Target assignment</th>
                </tr>
              </thead>
              <tbody>
                {compatibleRows.map((row) => {
                  const target = targets[row.key] ?? "";
                  const targetAssignment = cleanAssignments.find((assignment) => String(assignment.id) === target);
                  const mismatch = targetAssignment && targetAssignment.points_possible !== row.points_possible;
                  return (
                    <tr key={row.key} className="border-t border-slate-100 align-top">
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          aria-label={`Import ${row.name}`}
                          checked={selected.has(row.key)}
                          onChange={(event) => {
                            setSelected((previous) => {
                              const next = new Set(previous);
                              if (event.target.checked) next.add(row.key);
                              else next.delete(row.key);
                              return next;
                            });
                          }}
                        />
                      </td>
                      <td className="px-3 py-2">
                        <div className="font-medium">{row.name}</div>
                        <div className="text-xs text-slate-600">{formatPoints(row.points_possible)}</div>
                      </td>
                      <td className="px-3 py-2">{row.kind_label}</td>
                      <td className="px-3 py-2 text-xs text-slate-700">
                        {summaryCounts(row.counts) || "Assessment configuration"}
                        {row.asset_count ? `, ${row.asset_count} file${row.asset_count === 1 ? "" : "s"}` : ""}
                      </td>
                      <td className="px-3 py-2">
                        <label className="sr-only" htmlFor={`target-${row.key}`}>Target assignment for {row.name}</label>
                        <select
                          id={`target-${row.key}`}
                          value={target}
                          disabled={!selected.has(row.key)}
                          onChange={(event) => setTargets((previous) => ({ ...previous, [row.key]: event.target.value }))}
                          className="w-full min-w-52 rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
                        >
                          <option value="">Select target…</option>
                          {resolvedCanCreateNew ? <option value="new">+ New CornMark assignment</option> : null}
                          {cleanAssignments.map((assignment) => (
                            <option key={assignment.id} value={assignment.id}>
                              {assignment.name} ({formatPoints(assignment.points_possible)})
                            </option>
                          ))}
                        </select>
                        {mismatch && target !== "new" ? (
                          <p className="mt-1 text-xs text-amber-800">
                            Points differ: target has {formatPoints(targetAssignment.points_possible)}.
                          </p>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </ScrollRegion>
          {summary?.has_teaching_defaults ? (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                checked={effectiveApplyDefaults}
                disabled={!instructorInTarget}
                onChange={(event) => setApplyDefaults(event.target.checked)}
              />
              <span>
                <span className="font-medium">Apply exported teaching defaults to this course</span>
                <span className="block text-xs text-slate-600">
                  Changes the course-wide default rubric scoring mode, negative/over-maximum rubric behavior, and regrade-request window.
                  {instructorInTarget
                    ? " Instructors only."
                    : " Only instructors in the target course can apply teaching defaults."}
                </span>
              </span>
            </label>
          ) : null}
          <div className="flex justify-end gap-3">
            <Button variant="secondary" size="lg" type="button" onClick={onClose}>Cancel</Button>
            <Button variant="primary" size="lg" type="submit" disabled={busy || compatibleRows.length === 0}>
              {busy ? "Starting…" : "Import selected"}
            </Button>
          </div>
        </form>
      )}
    </ModalDialog>
  );
}
