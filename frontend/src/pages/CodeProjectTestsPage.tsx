import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  createManualCriterion,
  createProjectTest,
  deleteManualCriterion,
  deleteProjectTest,
  getCodeProject,
  listProjectVersions,
  reorderManualCriteria,
  reorderProjectTests,
  updateManualCriterion,
  updateProjectTest,
  type CodeProject,
  type CodeProjectTest,
  type ManualCriterion,
  type ProjectVersion,
} from "../api/client";
import { ManualCriteriaEditor } from "../components/ManualCriteriaEditor";
import { ProjectPublishControls } from "../components/ProjectPublishControls";
import { ProjectTestForm } from "../components/ProjectTestForm";
import { useFormErrors, type FieldErrorTargets } from "../components/formErrors";
import { ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";
import type { TestPayload } from "../lib/caseForms";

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

export function CodeProjectTestsPage() {
  usePageTitle("Tests");
  const { courseId: courseIdParam, projectId } = useParams<{
    courseId: string;
    projectId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(projectId ?? "");

  const [project, setProject] = useState<CodeProject | null>(null);
  const [versions, setVersions] = useState<ProjectVersion[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editingTest, setEditingTest] = useState<CodeProjectTest | "new" | null>(null);
  const testTargets: FieldErrorTargets = {
    name: { id: "pt-name", label: "Name" },
    kind: { id: "pt-kind", label: "Kind" },
    points: { id: "pt-points", label: "Points" },
    visibility: { id: "pt-visibility", label: "Visibility to students" },
    timeout_seconds: { id: "pt-timeout", label: "Timeout" },
    source: { id: "pt-source", label: "Unit-test source" },
    cases: { id: "case-0-name", label: "Cases" },
    target_function: { id: "pt-target", label: "Target function" },
  };
  const {
    fieldErrors: testFieldErrors,
    formError: testFormError,
    clearErrors: clearTestErrors,
    applyApiError: applyTestApiError,
  } = useFormErrors("Failed to save test.");
  const [testBusy, setTestBusy] = useState(false);
  const [confirmDeleteTestId, setConfirmDeleteTestId] = useState<number | null>(null);
  const criteriaTargets: FieldErrorTargets = {
    name: { id: "mc-new-name", label: "Name" },
    max_points: { id: "mc-new-max", label: "Max points" },
  };
  const {
    fieldErrors: criteriaFieldErrors,
    formError: criteriaFormError,
    clearErrors: clearCriteriaErrors,
    applyApiError: applyCriteriaApiError,
  } = useFormErrors("Criterion update failed.");

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      const [p, v] = await Promise.all([
        getCodeProject(courseId, pid),
        listProjectVersions(courseId, pid),
      ]);
      setProject(p);
      setVersions(v);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load project."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !project) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!project) {
    return <LoadingState label="Loading project…" />;
  }
  if (!courseId) return null;

  const revision = project.revision;
  const doc = project;
  const totals = project.totals;
  const nextVersion = (versions[0]?.version ?? 0) + 1;
  const zeroPointAssignment =
    project.points_possible === "0.00" || project.points_possible === "0";

  async function handleTestSubmit(payload: TestPayload) {
    setTestBusy(true);
    clearTestErrors();
    try {
      const doc =
        editingTest && editingTest !== "new"
          ? await updateProjectTest(courseId, pid, editingTest.id, payload)
          : await createProjectTest(courseId, pid, payload);
      setProject(doc);
      setEditingTest(null);
    } catch (e) {
      applyTestApiError(e, testTargets, "Failed to save test.");
    } finally {
      setTestBusy(false);
    }
  }

  async function handleDeleteTest(test: CodeProjectTest) {
    setBusy(true);
    clearTestErrors();
    try {
      setProject(await deleteProjectTest(courseId, pid, test.id, revision));
      setConfirmDeleteTestId(null);
    } catch (e) {
      applyTestApiError(e, testTargets, "Failed to delete test.");
    } finally {
      setBusy(false);
    }
  }

  async function handleMoveTest(test: CodeProjectTest, direction: -1 | 1) {
    const ids = doc.tests.map((t) => t.id);
    const from = ids.indexOf(test.id);
    const to = from + direction;
    if (from < 0 || to < 0 || to >= ids.length) return;
    [ids[from], ids[to]] = [ids[to], ids[from]];
    setBusy(true);
    clearTestErrors();
    try {
      setProject(await reorderProjectTests(courseId, pid, ids, revision));
    } catch (e) {
      applyTestApiError(e, testTargets, "Failed to reorder tests.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCriterionCreate(name: string, maxPoints: string) {
    clearCriteriaErrors();
    try {
      setProject(await createManualCriterion(courseId, pid, {
        name,
        max_points: maxPoints,
        expected_revision: revision,
      }));
      return true;
    } catch (e) {
      applyCriteriaApiError(e, criteriaTargets, "Failed to add criterion.");
      return false;
    }
  }

  async function handleCriterionUpdate(
    criterion: ManualCriterion,
    name: string,
    maxPoints: string,
  ) {
    clearCriteriaErrors();
    try {
      setProject(await updateManualCriterion(courseId, pid, criterion.id, {
        name,
        max_points: maxPoints,
        expected_revision: revision,
      }));
      return true;
    } catch (e) {
      applyCriteriaApiError(e, criteriaTargets, "Failed to update criterion.");
      return false;
    }
  }

  async function handleCriterionDelete(criterion: ManualCriterion) {
    clearCriteriaErrors();
    try {
      setProject(await deleteManualCriterion(courseId, pid, criterion.id, revision));
      return true;
    } catch (e) {
      applyCriteriaApiError(e, criteriaTargets, "Failed to delete criterion.");
      return false;
    }
  }

  async function handleCriterionMove(criterion: ManualCriterion, direction: -1 | 1) {
    const ids = doc.manual_criteria.map((c) => c.id);
    const from = ids.indexOf(criterion.id);
    const to = from + direction;
    if (from < 0 || to < 0 || to >= ids.length) return false;
    [ids[from], ids[to]] = [ids[to], ids[from]];
    clearCriteriaErrors();
    try {
      setProject(await reorderManualCriteria(courseId, pid, ids, revision));
      return true;
    } catch (e) {
      applyCriteriaApiError(e, criteriaTargets, "Failed to reorder criteria.");
      return false;
    }
  }

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h1 className="text-2xl font-bold">Tests</h1>
        <ProjectPublishControls
          courseId={courseId}
          projectId={pid}
          project={project}
          nextVersion={nextVersion}
          busy={busy}
          onBusyChange={setBusy}
          onProjectChange={async (doc) => {
            setProject(doc);
            setVersions(await listProjectVersions(courseId, pid));
          }}
        />
      </div>

      <section aria-labelledby="tests-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 id="tests-heading" className="text-lg font-semibold">
            Tests
          </h2>
          {editingTest === null ? (
            <button
              type="button"
              onClick={() => {
                clearTestErrors();
                setEditingTest("new");
              }}
              className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800"
            >
              Add test
            </button>
          ) : null}
        </div>
        {editingTest !== null ? (
          <ProjectTestForm
            test={editingTest === "new" ? null : editingTest}
            defaultKind={editingTest === "new" ? "unit_test" : undefined}
            language={project.language}
            revision={revision}
            submitting={testBusy}
            fieldErrors={testFieldErrors}
            formError={testFormError}
            fieldTargets={testTargets}
            onSubmit={(payload) => void handleTestSubmit(payload)}
            onCancel={() => {
              clearTestErrors();
              setEditingTest(null);
            }}
          />
        ) : null}
        {project.tests.length === 0 && editingTest === null ? (
          <p className="text-sm text-slate-600">No tests yet.</p>
        ) : (
          <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
            {project.tests.map((test, index) => (
              <li key={test.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                <span className="w-6 text-sm text-slate-600">{index + 1}.</span>
                <span className="flex-1 text-sm font-medium">{test.name}</span>
                <span className="text-xs text-slate-600">{test.kind}</span>
                <span className="text-sm text-slate-600">{test.points} pts</span>
                <span
                  className={`text-xs ${test.visibility === "visible" ? "text-emerald-700" : "text-slate-600"}`}
                >
                  {test.visibility}
                </span>
                <span className="text-xs text-slate-600">{test.timeout_seconds}s</span>
                <button
                  type="button"
                  disabled={busy || index === 0}
                  onClick={() => void handleMoveTest(test, -1)}
                  className="text-sm text-sky-700 hover:underline disabled:text-slate-300"
                  aria-label={`Move ${test.name} up`}
                >
                  ↑
                </button>
                <button
                  type="button"
                  disabled={busy || index === project.tests.length - 1}
                  onClick={() => void handleMoveTest(test, 1)}
                  className="text-sm text-sky-700 hover:underline disabled:text-slate-300"
                  aria-label={`Move ${test.name} down`}
                >
                  ↓
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    clearTestErrors();
                    setEditingTest(test);
                  }}
                  className="text-sm text-sky-700 hover:underline disabled:opacity-50"
                >
                  Edit
                </button>
                {confirmDeleteTestId === test.id ? (
                  <span className="flex items-center gap-2 text-sm">
                    <span className="text-red-700">Delete?</span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleDeleteTest(test)}
                      className="font-medium text-red-700 hover:underline"
                    >
                      Confirm
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteTestId(null)}
                      className="text-slate-600 hover:underline"
                    >
                      Keep
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setConfirmDeleteTestId(test.id)}
                    className="text-sm text-red-700 hover:underline disabled:opacity-50"
                  >
                    Delete
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <ManualCriteriaEditor
        criteria={project.manual_criteria}
        busy={busy}
        fieldErrors={criteriaFieldErrors}
        formError={criteriaFormError}
        clearErrors={clearCriteriaErrors}
        onCreate={handleCriterionCreate}
        onUpdate={handleCriterionUpdate}
        onDelete={handleCriterionDelete}
        onMove={handleCriterionMove}
      />

      <section aria-labelledby="totals-heading" className="space-y-2">
        <h2 id="totals-heading" className="text-lg font-semibold">
          Points total
        </h2>
        <dl className="grid max-w-md grid-cols-2 gap-x-6 gap-y-1 rounded-lg border border-slate-200 bg-white p-4 text-sm">
          <dt className="text-slate-600">Test points</dt>
          <dd className="text-right font-medium">{totals.test_total}</dd>
          <dt className="text-slate-600">Manual criteria max</dt>
          <dd className="text-right font-medium">{totals.criteria_total}</dd>
          <dt className="text-slate-600">Combined</dt>
          <dd className="text-right font-medium">{totals.combined_total}</dd>
          <dt className="text-slate-600">LMS assignment max</dt>
          <dd className="text-right font-medium">{totals.points_possible}</dd>
        </dl>
        {totals.points_match ? (
          <p className="text-sm text-emerald-700">Combined total matches the LMS maximum.</p>
        ) : (
          <div className="text-sm text-amber-700">
            <p>
              Combined total does not match the LMS maximum; publishing is blocked until
              they agree.
            </p>
            {totals.publish_blockers.length > 0 ? (
              <ul className="mt-1 list-disc pl-5">
                {totals.publish_blockers.map((blocker) => (
                  <li key={blocker}>{blocker}</li>
                ))}
              </ul>
            ) : null}
          </div>
        )}
        {zeroPointAssignment ? (
          <p className="text-sm text-amber-700">
            This LMS assignment is worth 0 points. Publishing requires every test at 0
            points and no manual criteria (criteria must have a positive maximum).
          </p>
        ) : null}
      </section>
    </div>
  );
}
