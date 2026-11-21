/**
 * Per-question grading controls (P07-02).
 *
 * Right pane of the grading workspace: rubric item toggles (grouped),
 * manual score when the leaf is manual-mode, adjustment, comment with
 * recent saved-comment suggestions, authoritative score display, and an
 * explicit Save that goes through the CAS-guarded results API. All
 * validation is server-side; conflicts keep local inputs for explicit
 * resolution.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  createGradingResult,
  getQuestionComments,
  getRubric,
  getVersionResult,
  previewScore,
  updateGradingResult,
  type GradingResult,
  type Rubric,
  type SavedCommentSuggestion,
  type ScorePreview,
  type VersionResult,
} from "../api/client";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return fallback;
}

interface GradingControlsProps {
  courseId: string;
  assignmentId: number;
  versionId: number;
  questionId: number;
  /** Leaf maximum points (decimal string) from the outline. */
  maxPoints: string | null;
}

export function GradingControls({
  courseId,
  assignmentId,
  versionId,
  questionId,
  maxPoints,
}: GradingControlsProps) {
  const [rubric, setRubric] = useState<Rubric | null>(null);
  const [result, setResult] = useState<VersionResult | null>(null);
  const [suggestions, setSuggestions] = useState<SavedCommentSuggestion[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [manualScore, setManualScore] = useState("");
  const [adjustment, setAdjustment] = useState("0.00");
  const [comment, setComment] = useState("");

  const [preview, setPreview] = useState<ScorePreview | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedFlash, setSavedFlash] = useState(false);
  const previewTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Monotonic request id: only the newest preview response may update the
  // displayed score — a slow earlier response must not overwrite newer
  // inputs' result.
  const previewSeq = useRef(0);

  // Load rubric + existing result + suggestions for the selected question.
  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setLoadError(null);
      setSaveError(null);
      setSavedFlash(false);
      setPreview(null);
    });
    Promise.all([
      getRubric(courseId, assignmentId, questionId),
      getVersionResult(courseId, assignmentId, versionId, questionId).catch((e) => {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }),
      getQuestionComments(courseId, assignmentId, questionId),
    ])
      .then(([r, res, comments]) => {
        if (cancelled) return;
        setRubric(r);
        setResult(res);
        setSuggestions(comments);
        setSelected(new Set(res?.selected_item_ids ?? []));
        setManualScore(res?.manual_score ?? "");
        setAdjustment(res?.adjustment ?? "0.00");
        setComment(res?.comment ?? "");
      })
      .catch((e) => {
        if (!cancelled) setLoadError(errorMessage(e, "Failed to load grading controls."));
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, assignmentId, versionId, questionId]);

  const isManual = rubric?.scoring_mode === "manual";

  // Debounced authoritative score preview while inputs are dirty.
  useEffect(() => {
    if (!rubric || saving) return;
    if (previewTimer.current) clearTimeout(previewTimer.current);
    previewTimer.current = setTimeout(() => {
      const seq = ++previewSeq.current;
      const body: Record<string, unknown> = {
        question_id: questionId,
        selected_item_ids: [...selected],
      };
      if (isManual && manualScore.trim() !== "") body.manual_score = manualScore.trim();
      if (adjustment.trim() !== "") body.adjustment = adjustment.trim();
      previewScore(courseId, assignmentId, body as never)
        .then((p) => {
          if (previewSeq.current === seq) setPreview(p);
        })
        .catch(() => {
          if (previewSeq.current === seq) setPreview(null);
        });
    }, 400);
    return () => {
      if (previewTimer.current) clearTimeout(previewTimer.current);
    };
  }, [
    rubric,
    isManual,
    selected,
    manualScore,
    adjustment,
    questionId,
    courseId,
    assignmentId,
    saving,
  ]);

  const toggleItem = useCallback((id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    setSavedFlash(false);
  }, []);

  const save = useCallback(async () => {
    setSaving(true);
    setSaveError(null);
    setSavedFlash(false);
    const body = {
      selected_item_ids: [...selected],
      adjustment: adjustment.trim() === "" ? "0.00" : adjustment.trim(),
      comment,
      ...(isManual ? { manual_score: manualScore.trim() === "" ? null : manualScore.trim() } : {}),
    };
    try {
      const saved: GradingResult = result
        ? await updateGradingResult(courseId, assignmentId, result.id, {
            ...body,
            expected_revision: result.revision,
          })
        : await createGradingResult(courseId, assignmentId, {
            ...body,
            expected_revision: 0,
            submission_version_id: versionId,
            question_id: questionId,
          });
      setResult(saved as unknown as VersionResult);
      setSavedFlash(true);
    } catch (e) {
      // Keep all local inputs; surface the conflict/failure for explicit
      // resolution (PLAN.md: never silently overwrite or lose edits).
      setSaveError(
        e instanceof ApiError && e.status === 409
          ? `Save conflict: ${errorMessage(e, "the result changed elsewhere")}. Your inputs are kept; reload to compare.`
          : errorMessage(e, "Save failed; your inputs are kept."),
      );
    } finally {
      setSaving(false);
    }
  }, [
    courseId,
    assignmentId,
    versionId,
    questionId,
    result,
    selected,
    manualScore,
    adjustment,
    comment,
    isManual,
  ]);

  const entries = rubric?.entries ?? [];
  const scoreDisplay = preview?.score ?? result?.score ?? null;
  const maxDisplay = preview?.max_points ?? result?.max_points ?? maxPoints;

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-slate-200 px-3 py-2">
        <div className="flex items-baseline justify-between gap-2">
          <span className="text-sm font-medium text-slate-700">Score</span>
          <span className="text-sm text-slate-900" aria-live="polite">
            {scoreDisplay !== null ? scoreDisplay : "—"}
            {maxDisplay !== null ? ` / ${maxDisplay}` : ""}
          </span>
        </div>
        {result && (
          <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
            <span>
              {result.status === "graded" ? "Graded" : "Draft"} · rev {result.revision}
            </span>
            {result.last_grader_email && <span>· {result.last_grader_email}</span>}
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-3">
        {loadError && (
          <div role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {loadError}
          </div>
        )}

        {rubric && entries.length > 0 && !isManual && (
          <fieldset>
            <legend className="text-sm font-medium text-slate-700">Rubric</legend>
            <div className="mt-1 space-y-1">
              {entries.map((entry) =>
                entry.kind === "group" ? (
                  <div
                    key={entry.id}
                    className="pt-2 text-xs font-semibold uppercase tracking-wide text-slate-500"
                    style={{ paddingLeft: `${entry.depth * 12}px` }}
                  >
                    {entry.title}
                  </div>
                ) : (
                  <label
                    key={entry.id}
                    className="flex cursor-pointer items-start gap-2 rounded px-1 py-1 hover:bg-slate-50"
                    style={{ paddingLeft: `${entry.depth * 12 + 4}px` }}
                  >
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={selected.has(entry.id)}
                      onChange={() => toggleItem(entry.id)}
                    />
                    <span className="text-sm text-slate-800">
                      {entry.title}
                      {entry.points !== null && (
                        <span className="ml-1 text-slate-500">({entry.points})</span>
                      )}
                    </span>
                  </label>
                ),
              )}
            </div>
          </fieldset>
        )}
        {rubric && isManual && (
          <p className="text-sm text-slate-600">Manual scoring — no rubric items.</p>
        )}
        {rubric && entries.length === 0 && !isManual && (
          <p className="text-sm text-slate-600">No rubric items configured for this question.</p>
        )}

        {isManual && (
          <label className="block text-sm">
            <span className="font-medium text-slate-700">Manual score</span>
            <input
              type="text"
              inputMode="decimal"
              value={manualScore}
              onChange={(e) => {
                setManualScore(e.target.value);
                setSavedFlash(false);
              }}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
            />
          </label>
        )}

        <label className="block text-sm">
          <span className="font-medium text-slate-700">Adjustment</span>
          <input
            type="text"
            inputMode="decimal"
            value={adjustment}
            onChange={(e) => {
              setAdjustment(e.target.value);
              setSavedFlash(false);
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
          />
        </label>

        <div className="text-sm">
          <label className="block font-medium text-slate-700" htmlFor="grading-comment">
            Comment
          </label>
          <textarea
            id="grading-comment"
            value={comment}
            onChange={(e) => {
              setComment(e.target.value);
              setSavedFlash(false);
            }}
            rows={3}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
          />
          {suggestions.length > 0 && (
            <div className="mt-2">
              <p className="text-xs font-medium text-slate-500">Recent comments</p>
              <ul className="mt-1 space-y-1">
                {suggestions.map((s) => (
                  <li key={s.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setComment(s.text);
                        setSavedFlash(false);
                      }}
                      className="w-full rounded border border-slate-200 bg-slate-50 px-2 py-1 text-left text-xs text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-sky-600"
                    >
                      {s.text}
                      <span className="block text-slate-400">
                        {s.author_email} · used {s.usage_count}×
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>

      <div className="border-t border-slate-200 p-3">
        {saveError && (
          <div role="alert" className="mb-2 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {saveError}
          </div>
        )}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void save()}
            disabled={saving || rubric === null}
            className="rounded bg-sky-700 px-4 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            {saving ? "Saving…" : "Save"}
          </button>
          {savedFlash && <span className="text-sm text-emerald-700">Saved.</span>}
        </div>
      </div>
    </div>
  );
}

export default GradingControls;
