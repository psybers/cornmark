import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  ApiError,
  getAttemptResults,
  getCourse,
  getProjectGradingMatrix,
  upsertManualScore,
  type ProjectGradingMatrix,
  type ProjectMatrixRow,
  type StaffAttemptResults,
} from "../api/client";
import {
  GradingShortcutHelpButton,
  GradingShortcutHelpDialog,
  useGradingWorkspaceShortcuts,
} from "../components/GradingWorkspaceShortcuts";
import { InlineRouterLink } from "../components/InlineLink";
import { StatusText } from "../components/StatusText";
import { HelpLink } from "../components/HelpLink";
import { ErrorState, InlineError, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { formatPoints } from "../lib/points";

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

function gradeHref(
  courseId: string,
  projectId: number,
  criterionKey: string,
  attemptId: number,
): string {
  return `/courses/${courseId}/code-projects/${projectId}/grading/criteria/${criterionKey}/attempts/${attemptId}`;
}

function uniqueAttemptRows(matrix: ProjectGradingMatrix): ProjectMatrixRow[] {
  const seen = new Set<number>();
  const rows: ProjectMatrixRow[] = [];
  for (const row of matrix.rows) {
    if (!row.selected_attempt_id || seen.has(row.selected_attempt_id)) continue;
    seen.add(row.selected_attempt_id);
    rows.push(row);
  }
  return rows;
}

export function ProjectManualGradePage() {
  usePageTitle("Manual project grading");
  const { courseId: courseIdParam, projectId, criterionKey, attemptId } = useParams<{
    courseId: string;
    projectId: string;
    criterionKey: string;
    attemptId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(projectId ?? "");
  const aid = Number(attemptId ?? "");
  const key = criterionKey ?? "";
  const navigate = useNavigate();

  const [matrix, setMatrix] = useState<ProjectGradingMatrix | null>(null);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [results, setResults] = useState<StaffAttemptResults | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [score, setScore] = useState("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [initializedFor, setInitializedFor] = useState("");
  const [helpOpen, setHelpOpen] = useState(false);
  const loadVersion = useRef(0);
  const latestValues = useRef({ score: "", comment: "" });

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid) || Number.isNaN(aid)) return;
    const version = ++loadVersion.current;
    try {
      const [m, r, course] = await Promise.all([
        getProjectGradingMatrix(courseId, pid),
        getAttemptResults(courseId, pid, aid),
        getCourse(courseId).catch(() => null),
      ]);
      if (version !== loadVersion.current || r.attempt_id !== aid) return;
      setMatrix(m);
      setTimeZone(course?.lms_time_zone ?? null);
      setResults(r);
      setError(null);
    } catch (e) {
      if (version !== loadVersion.current) return;
      setError(errorDetail(e, "Failed to load the manual grading entry."));
    }
  }, [courseId, pid, aid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const currentResults = results?.attempt_id === aid ? results : null;
  const criterion = useMemo(
    () => currentResults?.manual_criteria.find((c) => c.stable_key === key) ?? null,
    [currentResults, key],
  );

  const formKey = `${aid}:${key}`;
  if (criterion && initializedFor !== formKey) {
    const initialScore = criterion.score ?? "";
    const initialComment = criterion.comment ?? "";
    setInitializedFor(formKey);
    setScore(initialScore);
    setComment(initialComment);
    setSaved(false);
    setSaveError(null);
  }

  useEffect(() => {
    latestValues.current = { score, comment };
  }, [score, comment]);

  const targets = useMemo(() => (matrix ? uniqueAttemptRows(matrix) : []), [matrix]);
  const currentIndex = targets.findIndex((r) => r.selected_attempt_id === aid);
  const row = currentIndex >= 0 ? targets[currentIndex] : null;
  const matrixCriterion = matrix?.criteria.find((c) => c.criterion_key === key) ?? null;

  function targetHref(target: ProjectMatrixRow): string | null {
    return target.selected_attempt_id
      ? gradeHref(courseId, pid, key, target.selected_attempt_id)
      : null;
  }

  function nextUngradedTarget(): ProjectMatrixRow | null {
    if (targets.length === 0 || currentIndex < 0) return null;
    for (let offset = 1; offset <= targets.length; offset += 1) {
      const target = targets[(currentIndex + offset) % targets.length];
      if (target.selected_attempt_id === aid) continue;
      const cell = target.manual_cells.find((c) => c.criterion_key === key);
      if (cell && (cell.state === "ungraded" || cell.state === "needs_regrade")) {
        return target;
      }
    }
    return null;
  }

  async function save(advance: boolean) {
    if (!criterion || busy) return;
    setBusy(true);
    setSaveError(null);
    setSaved(false);
    try {
      await upsertManualScore(courseId, pid, aid, key, {
        score: score === "" ? null : score,
        comment,
        expected_revision: criterion.score_revision,
      });
      const next = advance ? nextUngradedTarget() : null;
      const href = next ? targetHref(next) : null;
      await load();
      setSaved(true);
      const noNewerEdits =
        latestValues.current.score === score &&
        latestValues.current.comment === comment;
      if (href && noNewerEdits) navigate(href);
    } catch (e) {
      // Local input is deliberately preserved so a revision conflict or
      // validation failure never silently overwrites the grader's work.
      setSaveError(errorDetail(e, "Failed to save the manual score."));
    } finally {
      setBusy(false);
    }
  }

  const previous = currentIndex > 0 ? targets[currentIndex - 1] : null;
  const next = currentIndex >= 0 && currentIndex < targets.length - 1 ? targets[currentIndex + 1] : null;
  const nextUngraded = nextUngradedTarget();
  const dirty = criterion
    ? score !== (criterion.score ?? "") || comment !== (criterion.comment ?? "")
    : false;
  const confirmDiscardIfDirty = () =>
    !dirty || window.confirm("Discard unsaved manual grading changes?");
  const navigateToTarget = (target: ProjectMatrixRow | null) => {
    const href = target ? targetHref(target) : null;
    if (href && confirmDiscardIfDirty()) navigate(href);
  };
  const guardNavigation = (e: { preventDefault: () => void }) => {
    if (!confirmDiscardIfDirty()) e.preventDefault();
  };
  const openHelp = useCallback(() => setHelpOpen(true), []);
  useGradingWorkspaceShortcuts({
    enabled: !helpOpen,
    onPrevious: previous ? () => navigateToTarget(previous) : undefined,
    onNext: next ? () => navigateToTarget(next) : undefined,
    onNextUngraded: nextUngraded ? () => navigateToTarget(nextUngraded) : undefined,
    onSave: () => void save(false),
    onSaveAndNext: () => void save(true),
    onOpenHelp: openHelp,
  });

  if (error && !currentResults) return <ErrorState detail={error} onRetry={() => void load()} />;
  if (!matrix || !currentResults) return <LoadingState label="Loading manual entry…" />;

  if (!matrixCriterion || !criterion || !row) {
    return (
      <ErrorState
        detail="This manual entry is not part of the project's current grading version, or the attempt is no longer selected."
        onRetry={() => void load()}
      />
    );
  }

  const wholeProject = `/courses/${courseId}/code-projects/${pid}/submissions/${aid}`;
  const automatedTotal = row.automated_total === null ? "—" : formatPoints(row.automated_total);
  const projectTotalValue = row.adjusted_total ?? row.combined_total;
  const projectTotal = projectTotalValue === null ? "—" : formatPoints(projectTotalValue);

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <nav
        aria-label="Manual grading navigation"
        className="flex flex-wrap items-center justify-between gap-3 text-sm"
      >
        <span className="min-w-28">
          {previous ? (
            <InlineRouterLink to={targetHref(previous) ?? "#"} onClick={guardNavigation}>
              ← Previous student
            </InlineRouterLink>
          ) : null}
        </span>
        <span className="text-slate-600">
          Manual entry {currentIndex + 1} of {targets.length}
        </span>
        <span className="flex min-w-28 items-center justify-end gap-2">
          {nextUngraded ? (
            <InlineRouterLink
              to={targetHref(nextUngraded) ?? "#"}
              onClick={guardNavigation}
              title="Next ungraded student (z)"
              className="text-amber-800 hover:text-amber-900"
            >
              Next ungraded
            </InlineRouterLink>
          ) : null}
          {next ? (
            <InlineRouterLink to={targetHref(next) ?? "#"} onClick={guardNavigation}>
              Next student →
            </InlineRouterLink>
          ) : null}
          <GradingShortcutHelpButton onOpen={openHelp} />
        </span>
      </nav>

      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold text-slate-900">
              {matrixCriterion.name}
            </h1>
            <HelpLink {...STAFF_HELP.projectManualGrading} />
          </div>
          <p className="mt-1 text-sm text-slate-600">
            {row.student_name}
            {row.group_id !== null ? ` · group #${row.group_id}` : ""} · attempt{" "}
            {row.attempt_number ?? aid} · max {formatPoints(matrixCriterion.max_points)}
          </p>
          <p className="mt-1 text-xs text-slate-600">
            Automated total {automatedTotal}; project total {projectTotal}.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link
            to={wholeProject}
            onClick={guardNavigation}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            View entire project
          </Link>
        </div>
      </div>


      <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
        <div className="text-sm text-slate-600">
          {criterion.needs_regrade ? (
            <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-amber-900">
              The criterion changed after this score was saved. Review and save it
              again before the project total can be complete.
            </p>
          ) : null}
          {criterion.graded_by_name || criterion.graded_by_email ? (
            <p className="mt-2">
              Last graded by {criterion.graded_by_name ?? criterion.graded_by_email}
              {criterion.graded_at
                ? ` · ${formatDateTimeInTimeZone(criterion.graded_at, timeZone)}`
                : ""}
            </p>
          ) : null}
        </div>

        <label className="block text-sm font-medium text-slate-700">
          Score
          <input
            type="text"
            inputMode="decimal"
            value={score}
            onChange={(e) => {
              latestValues.current.score = e.target.value;
              setScore(e.target.value);
              setSaved(false);
            }}
            aria-label={`Score for ${matrixCriterion.name}`}
            placeholder={`0.00–${matrixCriterion.max_points}`}
            className="mt-1 w-36 rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </label>

        <label className="block text-sm font-medium text-slate-700">
          Comment
          <textarea
            value={comment}
            onChange={(e) => {
              latestValues.current.comment = e.target.value;
              setComment(e.target.value);
              setSaved(false);
            }}
            aria-label={`Comment for ${matrixCriterion.name}`}
            rows={5}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </label>

        {saveError ? (
          <InlineError>{saveError}</InlineError>
        ) : null}
        {saved ? (
          <StatusText className="text-sm text-emerald-700">Saved.</StatusText>
        ) : null}

        <div className="flex flex-wrap gap-2">
          <Button
            variant="primary"
            size="lg"
            disabled={busy}
            onClick={() => void save(false)}
            title="Save (Ctrl/⌘+S)"
          >
            Save
          </Button>
          <Button
            variant="emphasis"
            size="lg"
            type="button"
            disabled={busy}
            onClick={() => void save(true)}
            title="Save and go to next ungraded student (Ctrl/⌘+Enter)"
          >
            Save &amp; next ungraded
          </Button>
        </div>
      </section>

      <GradingShortcutHelpDialog
        open={helpOpen}
        onClose={() => setHelpOpen(false)}
        saveShortcutsAvailable
        entries={[
          { keys: "← / →", description: "Previous / next student" },
          { keys: "z", description: "Next ungraded student", characterKey: true },
          { keys: "Ctrl/⌘+S", description: "Save" },
          { keys: "Ctrl/⌘+Enter", description: "Save and go to next ungraded student" },
          { keys: "?", description: "This help", characterKey: true },
        ]}
      />
    </div>
  );
}
