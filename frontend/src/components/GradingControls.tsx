/**
 * Per-question grading controls (P07-02/P07-03).
 *
 * Right pane of the grading workspace: rubric item toggles (grouped),
 * manual score when the leaf is manual-mode, adjustment, comment with
 * recent saved-comment suggestions, authoritative score display, and a
 * debounced autosave lifecycle.
 *
 * Save states are only ever shown after server acknowledgment:
 * clean → dirty → saving → saved | failed | conflict. Failed saves keep
 * every local input; conflicts preserve them for explicit resolution.
 * The parent registers a flush callback so pending work is saved before
 * question/route navigation.
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { isModifiedKeyEvent, isShortcutOwnedByTarget } from "../lib/keyboard";
import { useCharacterShortcutsEnabled } from "../lib/shortcutPreferences";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { InlineLoading } from "./states";
import { StatusText } from "./StatusText";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  partitionFieldErrors,
  useFormErrors,
  type FieldErrorMap,
  type FieldErrorTargets,
} from "./formErrors";
import {
  ApiError,
  applyGroupGrade,
  createGradingResult,
  getGroupGradePreview,
  getQuestionComments,
  getResultHistory,
  getRubric,
  getVersionResult,
  listGradingGroups,
  previewScore,
  updateGradingResult,
  type GradingGroup,
  type GradingGroupPreview,
  type GroupGradeBody,
  type GradingResult,
  type ResultHistoryEntry,
  type Rubric,
  type SavedCommentSuggestion,
  type ScorePreview,
  type VersionResult,
} from "../api/client";
import { Button } from "./Button";
import { formatPoints, formatScoreOutOf } from "../lib/points";
import { ScrollableList } from "./ScrollRegion";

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

type SaveState = "clean" | "dirty" | "saving" | "saved" | "failed" | "conflict";

const AUTOSAVE_DELAY_MS = 1500;

const GRADING_FIELD_TARGETS: FieldErrorTargets = {
  selected_item_ids: { id: "grading-rubric-items", label: "Rubric items" },
  manual_score: { id: "grading-manual-score", label: "Manual score" },
  adjustment: { id: "grading-adjustment", label: "Adjustment" },
  comment: { id: "grading-comment", label: "Comment" },
};

function appendCommentSuggestion(current: string, suggestion: string): string {
  if (!current.trim()) return suggestion;
  return /\s$/.test(current) ? `${current}${suggestion}` : `${current}\n${suggestion}`;
}

function adjustmentBoundsText(rubric: Rubric | null, maxPoints: string | null): string {
  const maximum = maxPoints !== null ? formatPoints(maxPoints) : "the question maximum";
  const lower = rubric?.allow_negative ? "may be negative" : "stay at or above 0";
  const upper = rubric?.allow_over_max
    ? `may exceed ${maximum}`
    : `stay at or below ${maximum}`;
  return `Final totals ${lower} and ${upper}.`;
}

// Compact one-line summary of an audit entry's post-save snapshot.
function historySummary(after: Record<string, unknown>): string {
  const score = after.manual_score ?? after.score ?? null;
  const status = typeof after.status === "string" ? after.status : "";
  return `${status}${score !== null ? ` · score ${String(score)}` : ""}`;
}

interface GradingControlsProps {
  courseId: string;
  assignmentId: number;
  versionId: number;
  questionId: number;
  /** Leaf maximum points (decimal string) from the outline. */
  maxPoints: string | null;
  /** Reports whether the form has unacknowledged edits (navigation guard). */
  onDirtyChange?: (dirty: boolean) => void;
  /** Registers an imperative flush: saves pending edits, resolves true on
   * success or when there is nothing to save, false on save failure. */
  registerFlush?: (fn: (() => Promise<boolean>) | null) => void;
  /** Called after each server-acknowledged save so the parent can refresh
   * derived state (e.g. the per-leaf status strip). */
  onSaved?: (result: VersionResult) => void;
  /** Bump to force a reload of rubric/result/comments from the server
   * (e.g. after an external "adjusted" regrade resolution). */
  reloadToken?: number;
  /** Course/LMS timezone for grading audit timestamps. */
  timeZone?: string | null;
  /** Suppresses the 1–9 rubric-item shortcuts (modal dialogs open). */
  suppressShortcuts?: boolean;
}

export function GradingControls({
  courseId,
  assignmentId,
  versionId,
  questionId,
  maxPoints,
  onDirtyChange,
  registerFlush,
  onSaved,
  reloadToken = 0,
  timeZone = null,
  suppressShortcuts = false,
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
  const [saveState, setSaveState] = useState<SaveState>("clean");
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
    setFieldErrors,
  } = useFormErrors("Save failed; your inputs are kept.");
  // On a 409 the current authorized server result is fetched so the
  // grader can compare their preserved edits against it and choose an
  // explicit reload or reapply — never a silent overwrite (P08-02).
  const [serverResult, setServerResult] = useState<VersionResult | null>(null);
  const [serverResultError, setServerResultError] = useState(false);
  // The conflict refresh can legitimately 404 (result removed or the
  // question/version no longer readable) — surface that explicitly
  // instead of an endless "loading" state.
  const [serverResultMissing, setServerResultMissing] = useState(false);
  // Append-only save history for the loaded result (P08-03): fetched
  // per result+revision so it stays current after every acknowledged
  // save without polling. Keyed so a stale result's entries never
  // render under a new question.
  const [history, setHistory] = useState<{
    key: string;
    entries: ResultHistoryEntry[];
  } | null>(null);
  const [historyErrorKey, setHistoryErrorKey] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);

  // Similar-answer group grading (P13-02, contract §9): when this answer
  // belongs to a finalized group, the current form inputs can be applied
  // to every member — each gets its own audited result server-side.
  const [gradingGroup, setGradingGroup] = useState<GradingGroup | null>(null);
  const [groupPreview, setGroupPreview] = useState<GradingGroupPreview | null>(null);
  const [groupConfirmOpen, setGroupConfirmOpen] = useState(false);
  const [groupBusy, setGroupBusy] = useState(false);
  const [groupMessage, setGroupMessage] = useState<string | null>(null);

  const previewTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Monotonic request id: only the newest preview response may update the
  // displayed score — a slow earlier response must not overwrite newer
  // inputs' result.
  const previewSeq = useRef(0);
  const dirtyRef = useRef(false);
  const savingRef = useRef(false);
  const inFlightRef = useRef<Promise<boolean> | null>(null);
  const saveRef = useRef<() => Promise<boolean>>(async () => false);
  const mountedRef = useRef(true);
  // Latest form values, refreshed every render — used to detect edits
  // made while a save request was in flight.
  const latestRef = useRef({ selected, manualScore, adjustment, comment });
  // Mirror of `result` readable inside async callbacks — reapply swaps
  // the CAS baseline to the freshly fetched server revision.
  const resultRef = useRef<VersionResult | null>(null);
  useEffect(() => {
    latestRef.current = { selected, manualScore, adjustment, comment };
    resultRef.current = result;
  });

  const setDirty = useCallback(
    (dirty: boolean) => {
      dirtyRef.current = dirty;
      setSaveState((prev) => {
        if (dirty) return prev === "saving" ? prev : "dirty";
        return prev === "saving" ? prev : "clean";
      });
      onDirtyChange?.(dirty);
    },
    [onDirtyChange],
  );

  const markDirty = useCallback(() => {
    setSaveMessage(null);
    setDirty(true);
  }, [setDirty]);

  // Load rubric + existing result + suggestions for the selected question.
  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setLoadError(null);
      setSaveMessage(null);
      clearErrors();
      setPreview(null);
      setSaveState("clean");
      dirtyRef.current = false;
      setServerResult(null);
      setServerResultError(false);
      setServerResultMissing(false);
      onDirtyChange?.(false);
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
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [courseId, assignmentId, versionId, questionId, reloadToken]);

  const isManual = rubric?.scoring_mode === "manual";

  // Finalized group containing this answer (P13-02). Failures hide the
  // panel — group grading is additive and must never break grading.
  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setGradingGroup(null);
      setGroupPreview(null);
      setGroupConfirmOpen(false);
      setGroupMessage(null);
    });
    listGradingGroups(courseId, assignmentId, questionId, versionId)
      .then((res) => {
        if (!cancelled) setGradingGroup(res.results[0] ?? null);
      })
      .catch(() => {
        if (!cancelled) setGradingGroup(null);
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, assignmentId, questionId, versionId]);

  /** Fetch the fresh affected-answers preview before applying. */
  const openGroupGrade = useCallback(() => {
    if (!gradingGroup) return;
    setGroupBusy(true);
    setGroupMessage(null);
    getGroupGradePreview(courseId, assignmentId, gradingGroup.run_id, gradingGroup.group.id)
      .then((preview) => {
        setGroupPreview(preview);
        setGroupConfirmOpen(true);
      })
      .catch((e) => {
        setGroupMessage(errorMessage(e, "Could not load the group preview."));
      })
      .finally(() => setGroupBusy(false));
  }, [courseId, assignmentId, gradingGroup]);

  /**
   * Apply the current form inputs to every group member. The grade
   * originates at group level — the server writes each member's own
   * result; nothing is copied from this answer's saved result.
   */
  const applyGradeToGroup = useCallback(async () => {
    if (!gradingGroup || groupBusy) return;
    setGroupBusy(true);
    setGroupMessage(null);
    const body: GroupGradeBody = {
      selected_item_ids: [...selected],
      adjustment: adjustment.trim() === "" ? "0.00" : adjustment.trim(),
      comment,
      manual_score: isManual
        ? manualScore.trim() === ""
          ? null
          : manualScore.trim()
        : null,
    };
    const sentInputs = { selected: new Set(selected), manualScore, adjustment, comment };
    try {
      const res = await applyGroupGrade(
        courseId,
        assignmentId,
        gradingGroup.run_id,
        gradingGroup.group.id,
        body,
      );
      if (!mountedRef.current) return;
      const byVersion = new Map(
        res.results.map((r) => [r.submission_version_id, r]),
      );
      const own = byVersion.get(versionId) ?? null;
      if (own !== null) {
        const saved = own as unknown as VersionResult;
        setResult(saved);
        resultRef.current = saved;
        onSaved?.(saved);
      }
      // Reflect every member's new result in the group member list —
      // the apply response carries each member's saved result.
      setGradingGroup((g) =>
        g === null
          ? g
          : {
              ...g,
              members: g.members.map((m) => {
                const r = byVersion.get(m.submission_version_id);
                return r === undefined
                  ? m
                  : { ...m, result: r as GradingGroup["members"][number]["result"] };
              }),
            },
      );
      setGroupConfirmOpen(false);
      setGroupPreview(null);
      setGroupMessage(
        `Applied to ${res.member_count} answer${res.member_count === 1 ? "" : "s"}. Each member keeps its own editable result.`,
      );
      // Reconcile the member list with the server — the apply response
      // is authoritative for the write, but the list payload is the
      // same source the panel originally rendered from.
      listGradingGroups(courseId, assignmentId, questionId, versionId)
        .then((list) => {
          if (mountedRef.current) setGradingGroup(list.results[0] ?? null);
        })
        .catch(() => {});
      const l = latestRef.current;
      const unchanged =
        l.manualScore === sentInputs.manualScore &&
        l.adjustment === sentInputs.adjustment &&
        l.comment === sentInputs.comment &&
        l.selected.size === sentInputs.selected.size &&
        [...l.selected].every((id) => sentInputs.selected.has(id));
      if (unchanged) {
        setDirty(false);
        setSaveState("saved");
      }
    } catch (e) {
      if (!mountedRef.current) return;
      if (e instanceof ApiError && e.status === 409) {
        setGroupMessage(
          `Group grade conflict: ${errorMessage(e, "the group or a member result changed")}. Reload the group preview and retry — nothing was written.`,
        );
      } else {
        applyApiError(e, GRADING_FIELD_TARGETS, "Group grade failed; nothing was written.");
      }
    } finally {
      setGroupBusy(false);
    }
  }, [
    courseId,
    assignmentId,
    questionId,
    versionId,
    gradingGroup,
    groupBusy,
    selected,
    manualScore,
    adjustment,
    comment,
    isManual,
    setDirty,
    onSaved,
    applyApiError,
  ]);

  // Load the append-only history whenever the result identity or its
  // acknowledged revision changes (P08-03).
  const resultId = result?.id ?? null;
  const resultRevision = result?.revision ?? null;
  const historyKey =
    resultId === null ? null : `${resultId}:${resultRevision ?? 0}`;
  useEffect(() => {
    if (resultId === null || historyKey === null) return;
    let cancelled = false;
    getResultHistory(courseId, assignmentId, resultId)
      .then((entries) => {
        if (!cancelled) setHistory({ key: historyKey, entries });
      })
      .catch(() => {
        if (!cancelled) setHistoryErrorKey(historyKey);
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, assignmentId, resultId, historyKey]);
  const historyEntries =
    history !== null && history.key === historyKey ? history.entries : null;
  const historyFailed = historyErrorKey === historyKey;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Debounced authoritative score preview while inputs are dirty.
  useEffect(() => {
    if (!rubric || savingRef.current) return;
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
  ]);

  const toggleItem = useCallback(
    (id: number) => {
      setSelected((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      });
      clearFieldError("selected_item_ids");
      markDirty();
    },
    [clearFieldError, markDirty],
  );

  // 1–9 toggles the corresponding *item* (groups are not numbered targets).
  // Only the first nine selectable items get a shortcut.
  const itemShortcuts = useMemo(() => {
    const map = new Map<number, number>(); // entry id -> 1-based shortcut number
    if (!rubric) return map;
    let n = 0;
    for (const entry of rubric.entries) {
      if (entry.kind !== "item") continue;
      n += 1;
      if (n <= 9) map.set(entry.id, n);
    }
    return map;
  }, [rubric]);

  const [shortcutNote, setShortcutNote] = useState<{ n: number; text: string }>({
    n: 0,
    text: "",
  });

  // WCAG 2.1.4 turn-off: the digit shortcuts are bare printable
  // characters, so the user's keyboard-shortcut preference governs them.
  const characterShortcutsEnabled = useCharacterShortcutsEnabled();

  useLayoutEffect(() => {
    if (suppressShortcuts || !characterShortcutsEnabled || itemShortcuts.size === 0) return;
    const byNumber = new Map<number, number>();
    for (const [id, num] of itemShortcuts) byNumber.set(num, id);
    const onKey = (e: KeyboardEvent) => {
      if (isShortcutOwnedByTarget(e.target) || isModifiedKeyEvent(e)) return;
      if (e.key.length !== 1 || e.key < "1" || e.key > "9") return;
      const id = byNumber.get(Number(e.key));
      if (id === undefined) return;
      e.preventDefault();
      const entry = rubric?.entries.find((en) => en.id === id);
      toggleItem(id);
      setShortcutNote((a) => ({
        n: a.n + 1,
        text: `Rubric item ${e.key} ${selected.has(id) ? "deselected" : "selected"}: ${entry?.title ?? ""}`,
      }));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [suppressShortcuts, characterShortcutsEnabled, itemShortcuts, rubric, selected, toggleItem]);

  /** Fetch the current authorized server result for conflict comparison. */
  const loadServerResult = useCallback(() => {
    setServerResultError(false);
    setServerResultMissing(false);
    getVersionResult(courseId, assignmentId, versionId, questionId)
      .then((latest) => {
        if (mountedRef.current) setServerResult(latest);
      })
      .catch((e) => {
        if (!mountedRef.current) return;
        if (e instanceof ApiError && e.status === 404) {
          // The conflicting write was a create that has since been
          // removed, or the result is otherwise absent — nothing to
          // compare against.
          setServerResult(null);
          setServerResultMissing(true);
        } else {
          setServerResultError(true);
        }
      });
  }, [courseId, assignmentId, versionId, questionId]);

  /**
   * Perform one save request with the current inputs. Resolves true
   * only after server acknowledgment.
   */
  const doSave = useCallback(async (): Promise<boolean> => {
    savingRef.current = true;
    setSaveState("saving");
    setSaveMessage(null);
    const body = {
        selected_item_ids: [...selected],
        adjustment: adjustment.trim() === "" ? "0.00" : adjustment.trim(),
        comment,
        ...(isManual
          ? { manual_score: manualScore.trim() === "" ? null : manualScore.trim() }
          : {}),
      };
      // Snapshot the exact inputs sent so a successful response only
      // clears dirty state when nothing newer was typed mid-flight.
      const sentInputs = {
        selected: new Set(selected),
        manualScore,
        adjustment,
        comment,
      };
      try {
        const base = resultRef.current;
        const saved: GradingResult = base
          ? await updateGradingResult(courseId, assignmentId, base.id, {
              ...body,
              expected_revision: base.revision,
            })
          : await createGradingResult(courseId, assignmentId, {
              ...body,
              expected_revision: 0,
              submission_version_id: versionId,
              question_id: questionId,
            });
        if (!mountedRef.current) return true;
        setResult(saved as unknown as VersionResult);
        onSaved?.(saved as unknown as VersionResult);
        clearErrors();
        const l = latestRef.current;
        const unchanged =
          l.manualScore === sentInputs.manualScore &&
          l.adjustment === sentInputs.adjustment &&
          l.comment === sentInputs.comment &&
          l.selected.size === sentInputs.selected.size &&
          [...l.selected].every((id) => sentInputs.selected.has(id));
        if (unchanged) {
          setDirty(false);
          setSaveState("saved");
        } else {
          // Newer edits arrived during the request — keep them dirty and
          // schedule another save so they aren't reported as saved.
          setSaveState("dirty");
          setTimeout(() => {
            if (mountedRef.current && dirtyRef.current) void saveRef.current();
          }, AUTOSAVE_DELAY_MS);
        }
        return true;
      } catch (e) {
        if (!mountedRef.current) return false;
        if (e instanceof ApiError && e.status === 409) {
          setSaveState("conflict");
          setSaveMessage(
            `Save conflict: ${errorMessage(e, "the result changed elsewhere")}. Your inputs are kept — compare below, then reload or reapply.`,
          );
          loadServerResult();
        } else if (e instanceof ApiError && e.status === 401) {
          setSaveState("failed");
          setSaveMessage(
            "Your session expired. Your inputs are kept on this page — log in again, then retry.",
          );
        } else {
          setSaveState("failed");
          if (e instanceof ApiError) {
            const { known, unknown } = partitionFieldErrors(
              (e.fieldErrors ?? {}) as FieldErrorMap,
              GRADING_FIELD_TARGETS,
            );
            setFieldErrors(known);
            const unknownText = unknown.length ? ` (${unknown.join("; ")})` : "";
            setSaveMessage(
              Object.keys(known).length > 0
                ? `Save failed; your inputs are kept — correct the highlighted fields.${unknownText}`
                : `Save failed: ${e.message || "unexpected error"}. Your inputs are kept.${unknownText}`,
            );
          } else {
            // Network/abort failures carry no field-level detail.
            setSaveMessage("Save failed; your inputs are kept.");
          }
        }
        return false;
      } finally {
        savingRef.current = false;
      }
    },
    [
      courseId,
      assignmentId,
      versionId,
      questionId,
      selected,
      manualScore,
      adjustment,
      comment,
      isManual,
      setDirty,
      onSaved,
      loadServerResult,
      setFieldErrors,
      clearErrors,
    ],
  );

  /**
   * Save current inputs. Concurrent calls share the in-flight request
   * instead of failing, so a navigation flush awaits a running autosave
   * rather than reporting a false failure. Resolves true only after
   * server acknowledgment.
   */
  const save = useCallback((): Promise<boolean> => {
    if (inFlightRef.current) return inFlightRef.current;
    const run = doSave();
    inFlightRef.current = run;
    const clear = () => {
      if (inFlightRef.current === run) inFlightRef.current = null;
    };
    run.then(clear, clear);
    return run;
  }, [doSave]);

  /**
   * Adopt the fetched server result as both baseline and form values —
   * the explicit "reload" path. Local edits are discarded only by this
   * deliberate choice.
   */
  const adoptServerResult = useCallback(() => {
    const latest = serverResult;
    if (!latest) return;
    setSelected(new Set(latest.selected_item_ids));
    setManualScore(latest.manual_score ?? "");
    setAdjustment(latest.adjustment ?? "0.00");
    setComment(latest.comment ?? "");
    resultRef.current = latest;
    setResult(latest);
    setServerResult(null);
    setServerResultError(false);
    setServerResultMissing(false);
    setSaveMessage(null);
    setDirty(false);
  }, [serverResult, setDirty]);

  /**
   * Reapply the preserved local edits against the fetched server
   * revision — the explicit "reapply" path.
   */
  const reapplyEdits = useCallback(async () => {
    const latest = serverResult;
    if (!latest) return;
    resultRef.current = latest;
    setResult(latest);
    setServerResult(null);
    setServerResultError(false);
    setServerResultMissing(false);
    setSaveMessage(null);
    await save();
  }, [serverResult, save]);

  /** Dismiss the comparison and keep editing; autosave will retry and
   * surface a fresh conflict if the server result still differs. */
  const keepEditing = useCallback(() => {
    setServerResult(null);
    setServerResultError(false);
    setServerResultMissing(false);
    setSaveMessage(null);
    setSaveState("dirty");
  }, []);

  // Keep the imperative ref current for flush/autosave callers. Flush
  // awaits any in-flight save and keeps saving while edits remain dirty
  // (e.g. typed mid-flight), so navigation never proceeds on a false
  // "everything persisted" — bounded to avoid spinning on continuous input.
  // Retries must go through the *latest* save closure: a stale one would
  // resend pre-edit inputs (and a stale CAS revision) over newer edits.
  const latestSaveRef = useRef<() => Promise<boolean>>(async () => false);
  useEffect(() => {
    latestSaveRef.current = save;
    saveRef.current = async () => {
      for (let attempt = 0; attempt < 5 && dirtyRef.current; attempt += 1) {
        if (!(await latestSaveRef.current())) return false;
      }
      return !dirtyRef.current;
    };
  }, [save]);

  // Debounced autosave: only fires while there are unacknowledged edits.
  useEffect(() => {
    if (saveState !== "dirty") return;
    const t = setTimeout(() => {
      void saveRef.current();
    }, AUTOSAVE_DELAY_MS);
    return () => clearTimeout(t);
  }, [saveState, selected, manualScore, adjustment, comment]);

  // Navigation flush + dirty reporting for the parent.
  useEffect(() => {
    registerFlush?.(() => saveRef.current());
    return () => registerFlush?.(null);
  }, [registerFlush]);

  const scoreDisplay = preview?.score ?? result?.score ?? null;
  const maxDisplay = preview?.max_points ?? result?.max_points ?? maxPoints;

  // Conflict comparison rows (P08-02): local preserved edits vs the
  // fetched current server result. ``differs`` flags rows for emphasis.
  const itemTitle = (id: number) =>
    rubric?.entries.find((e) => e.id === id)?.title ?? `Item ${id}`;
  const namesFor = (ids: Iterable<number>) => {
    const list = [...ids];
    return list.length ? list.map(itemTitle).join(", ") : "None selected";
  };
  const conflictRows: { label: string; local: string; server: string; differs: boolean }[] =
    serverResult
      ? [
          {
            label: "Rubric items",
            local: namesFor(selected),
            server: namesFor(serverResult.selected_item_ids),
            differs:
              selected.size !== serverResult.selected_item_ids.length ||
              [...selected].some((id) => !serverResult.selected_item_ids.includes(id)),
          },
          ...(isManual
            ? [
                {
                  label: "Manual score",
                  local: manualScore.trim() || "—",
                  server: serverResult.manual_score ?? "—",
                  differs:
                    (manualScore.trim() || null) !== serverResult.manual_score,
                },
              ]
            : []),
          {
            label: "Adjustment",
            local: adjustment.trim() || "0.00",
            server: serverResult.adjustment,
            differs: adjustment.trim() !== serverResult.adjustment,
          },
          {
            label: "Comment",
            local: comment || "—",
            server: serverResult.comment || "—",
            differs: comment !== serverResult.comment,
          },
        ]
      : [];

  const statusLabel: Record<SaveState, string> = {
    clean: "",
    dirty: "Unsaved changes",
    saving: "Saving…",
    saved: "Saved",
    failed: "Save failed",
    conflict: "Conflict",
  };

  return (
    <div className="flex h-full flex-col">
      {/* Screen-reader announcements for shortcut actions (P07-04). */}
      <div aria-live="polite" className="sr-only">
        <span key={shortcutNote.n}>{shortcutNote.text}</span>
      </div>
      <div className="border-b border-slate-200 px-3 py-2">
        <div className="flex items-baseline justify-between gap-2">
          <span className="text-sm font-medium text-slate-700">Score</span>
          <span className="text-sm text-slate-900" aria-live="polite">
            {scoreDisplay !== null ? formatScoreOutOf(scoreDisplay, maxDisplay) : "—"}
          </span>
        </div>
        {result?.last_grader_email && (
          <div className="mt-1 text-xs text-slate-600">
            Graded last by {result.last_grader_email}
          </div>
        )}
        {result && (
          <div className="mt-1">
            <Button variant="text" size="xs"
              type="button"
              onClick={() => setHistoryOpen((o) => !o)}
              aria-expanded={historyOpen}
            >
              Grading history
              {historyEntries ? ` (${historyEntries.length})` : ""}
            </Button>
            {historyOpen && (
              <ScrollableList label="Grading history" className="mt-1 max-h-40 space-y-1 overflow-y-auto text-xs text-slate-600">
                {historyFailed && (
                  <li role="alert" className="text-red-700">
                    Could not load grading history.
                  </li>
                )}
                {!historyFailed && historyEntries === null && (
                  <li><InlineLoading size="xs" label="Loading history…" /></li>
                )}
                {!historyFailed &&
                  historyEntries !== null &&
                  historyEntries.length === 0 && <li>No saves recorded yet.</li>}
                {!historyFailed &&
                  historyEntries !== null &&
                  [...historyEntries].reverse().map((entry) => (
                    <li key={entry.id} className="rounded bg-slate-50 px-2 py-1">
                      <span className="font-medium">rev {entry.revision}</span>
                      {" · "}
                      {entry.actor_email ?? "unknown"}
                      {" · "}
                      {formatDateTimeInTimeZone(entry.created_at, timeZone)}
                      {entry.after && (
                        <span className="text-slate-600">
                          {" — "}
                          {historySummary(entry.after as Record<string, unknown>)}
                        </span>
                      )}
                    </li>
                  ))}
              </ScrollableList>
            )}
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-3">
        {loadError && (
          <div role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {loadError}
          </div>
        )}
        <FieldErrorSummary
          errors={fieldErrors}
          targets={GRADING_FIELD_TARGETS}
          autoFocus={false}
        />
        <FormError message={formError} />

        {rubric && rubric.entries.length > 0 && !isManual && (
          <fieldset
            id="grading-rubric-items"
            tabIndex={-1}
            aria-describedby={fieldErrors.selected_item_ids?.length ? "grading-rubric-items-error" : undefined}
          >
            <legend className="text-sm font-medium text-slate-700">Rubric</legend>
            <div className="mt-1 space-y-1">
              {rubric.entries.map((entry) =>
                entry.kind === "group" ? (
                  <div
                    key={entry.id}
                    className="pt-2 text-xs font-semibold uppercase tracking-wide text-slate-600"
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
                        <span className="ml-1 text-slate-600">({formatPoints(entry.points)})</span>
                      )}
                      {itemShortcuts.has(entry.id) && (
                        <kbd className="ml-2 rounded border border-slate-300 bg-slate-100 px-1 text-[10px] text-slate-600">
                          {itemShortcuts.get(entry.id)}
                        </kbd>
                      )}
                    </span>
                  </label>
                ),
              )}
            </div>
            <FieldErrors id="grading-rubric-items" messages={fieldErrors.selected_item_ids} />
          </fieldset>
        )}
        {rubric && isManual && (
          <p className="text-sm text-slate-600">Manual scoring — no rubric items.</p>
        )}
        {rubric && rubric.entries.length === 0 && !isManual && (
          <p className="text-sm text-slate-600">No rubric items configured for this question.</p>
        )}

        {isManual && (
          <label className="block text-sm">
            <span className="font-medium text-slate-700">Manual score</span>
            <input
              id="grading-manual-score"
              type="text"
              inputMode="decimal"
              value={manualScore}
              onChange={(e) => {
                setManualScore(e.target.value);
                clearFieldError("manual_score");
                markDirty();
              }}
              {...fieldErrorProps("grading-manual-score", fieldErrors.manual_score)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
            />
            <FieldErrors id="grading-manual-score" messages={fieldErrors.manual_score} />
          </label>
        )}

        <div className="text-sm">
          <label className="block font-medium text-slate-700" htmlFor="grading-adjustment">
            Adjustment
          </label>
          <input
            id="grading-adjustment"
            type="text"
            inputMode="decimal"
            value={adjustment}
            onChange={(e) => {
              setAdjustment(e.target.value);
              clearFieldError("adjustment");
              markDirty();
            }}
            {...fieldErrorProps(
              "grading-adjustment",
              fieldErrors.adjustment,
              "grading-adjustment-help",
            )}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
          />
          <p id="grading-adjustment-help" className="mt-1 text-xs text-slate-600">
            Signed adjustment in points: positive values add points; negative values
            subtract them. {adjustmentBoundsText(rubric, maxDisplay)}
          </p>
          <FieldErrors id="grading-adjustment" messages={fieldErrors.adjustment} />
        </div>

        <div className="text-sm">
          <label className="block font-medium text-slate-700" htmlFor="grading-comment">
            Comment
          </label>
          <textarea
            id="grading-comment"
            value={comment}
            onChange={(e) => {
              setComment(e.target.value);
              clearFieldError("comment");
              markDirty();
            }}
            {...fieldErrorProps("grading-comment", fieldErrors.comment)}
            rows={3}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
          />
          <FieldErrors id="grading-comment" messages={fieldErrors.comment} />
          {suggestions.length > 0 && (
            <div className="mt-2">
              <p className="text-xs font-medium text-slate-600">Recent comments</p>
              <p className="mt-0.5 text-xs text-slate-600">
                Choose one to append it without replacing the current comment.
              </p>
              <ul className="mt-1 space-y-1">
                {suggestions.map((s) => (
                  <li key={s.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setComment((current) => appendCommentSuggestion(current, s.text));
                        clearFieldError("comment");
                        markDirty();
                      }}
                      className="w-full rounded border border-slate-200 bg-slate-50 px-2 py-1 text-left text-xs text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-sky-600"
                    >
                      <span className="sr-only">Append recent comment: </span>
                      {s.text}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        {gradingGroup !== null && (
          <section
            aria-label="Similar-answer group"
            className="rounded border border-sky-200 bg-sky-50/60 p-3"
            data-testid="group-grade-panel"
          >
            <h3 className="text-sm font-medium text-slate-800">
              Similar-answer group
              {gradingGroup.group.label ? ` — ${gradingGroup.group.label}` : ""}
            </h3>
            <p className="mt-1 text-xs text-slate-600">
              This answer is one of {gradingGroup.member_count} in a finalized
              group. The inputs above can be applied to every member — each
              answer keeps its own editable result.
            </p>
            {gradingGroup.run_stale && (
              <p className="mt-1 text-xs font-medium text-amber-800">
                This grouping may be stale — review it on the Answer groups
                page before grading the group.
              </p>
            )}
            <ScrollableList label="Answer group members" className="mt-2 max-h-32 space-y-0.5 overflow-y-auto text-xs text-slate-600">
              {gradingGroup.members.map((m) => (
                <li key={m.submission_version_id} className="flex justify-between gap-2">
                  <span className="min-w-0 break-words">
                    {m.student_name}
                    {m.submission_version_id === versionId ? " (this answer)" : ""}
                  </span>
                  <span className="shrink-0 tabular-nums text-slate-600">
                    {m.result ? m.result.score : "ungraded"}
                  </span>
                </li>
              ))}
            </ScrollableList>
            {!groupConfirmOpen ? (
              <Button variant="secondary" size="sm" className="mt-2 border-sky-600 text-sky-800 hover:bg-sky-100"
                onClick={openGroupGrade}
                disabled={groupBusy}
              >
                {groupBusy ? "Loading preview…" : "Grade whole group…"}
              </Button>
            ) : (
              <div className="mt-2 rounded border border-sky-300 bg-white p-2">
                <p className="text-xs font-medium text-slate-700">
                  Apply this grade to all {groupPreview?.member_count ?? gradingGroup.member_count}{" "}
                  answers? Members are listed above.
                </p>
                <p className="mt-1 text-[11px] text-slate-600">
                  Members whose grade differs are overwritten with the current inputs;
                  exact matches do not add another history entry. Every result stays
                  individually editable.
                </p>
                <div className="mt-2 flex gap-2">
                  <Button
                    variant="primary"
                    size="sm"
                    type="button"
                    onClick={() => void applyGradeToGroup()}
                    disabled={groupBusy}
                  >
                    {groupBusy ? "Applying…" : "Apply to group"}
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    type="button"
                    onClick={() => {
                      setGroupConfirmOpen(false);
                      setGroupPreview(null);
                    }}
                    disabled={groupBusy}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            )}
            {groupMessage !== null && (
              <p role="status" className="mt-2 text-xs text-slate-700">
                {groupMessage}
              </p>
            )}
          </section>
        )}
      </div>

      <div className="border-t border-slate-200 p-3">
        {saveState === "conflict" && (
          <div
            className="mb-2 rounded border border-amber-300 bg-amber-50 p-3"
            data-testid="conflict-panel"
          >
            <h3 className="text-sm font-semibold text-amber-900">
              This result changed elsewhere
            </h3>
            {serverResultError ? (
              <div className="mt-2">
                <p className="text-sm text-amber-900">
                  Couldn&apos;t load the current server version.
                </p>
                <Button variant="secondary" size="sm" className="mt-2 border-amber-400 text-amber-900 hover:bg-amber-100"
                  onClick={loadServerResult}
                >
                  Try again
                </Button>
              </div>
            ) : serverResult ? (
              <>
                <p className="mt-1 text-xs text-amber-800">
                  Server rev {serverResult.revision}
                  {serverResult.last_grader_email
                    ? ` · last saved by ${serverResult.last_grader_email}`
                    : ""}
                  {serverResult.updated_at
                    ? ` · ${formatDateTimeInTimeZone(serverResult.updated_at, timeZone)}`
                    : ""}
                </p>
                <table className="mt-2 w-full text-left text-sm tabular-nums">
                  <thead className="border-b border-slate-200 bg-slate-50">
                    <tr className="text-amber-800">
                      <th scope="col" className="px-3 py-2 text-left font-semibold">
                        Field
                      </th>
                      <th scope="col" className="px-3 py-2 text-left font-semibold">
                        Your edits
                      </th>
                      <th scope="col" className="px-3 py-2 text-left font-semibold">
                        On server
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {conflictRows.map((row) => (
                      <tr
                        key={row.label}
                        className={row.differs ? "font-semibold" : ""}
                      >
                        <td className="px-3 py-2 text-amber-900">{row.label}</td>
                        <td className="px-3 py-2 max-w-44 break-words text-slate-800">
                          {row.local}
                        </td>
                        <td className="px-3 py-2 max-w-44 break-words text-slate-800">
                          {row.server}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button variant="secondary" size="md" className="border-amber-500 text-amber-900 hover:bg-amber-100"
                    onClick={adoptServerResult}
                  >
                    Use server version
                  </Button>
                  <Button variant="warning" size="md"
                    onClick={() => void reapplyEdits()}
                  >
                    Reapply my edits
                  </Button>
                  <Button variant="subtle" size="md" className="text-amber-900 hover:bg-amber-100"
                    onClick={keepEditing}
                  >
                    Keep editing
                  </Button>
                </div>
              </>
            ) : serverResultMissing ? (
              <div className="mt-2">
                <p className="text-sm text-amber-900">
                  The current server result is unavailable, so there is
                  nothing to compare against. Your edits are still kept —
                  you can retry the lookup or keep editing and save again.
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  <Button variant="secondary" size="sm" className="border-amber-400 text-amber-900 hover:bg-amber-100"
                    onClick={loadServerResult}
                  >
                    Try again
                  </Button>
                  <Button variant="subtle" size="sm" className="text-amber-900 hover:bg-amber-100"
                    onClick={keepEditing}
                  >
                    Keep editing
                  </Button>
                </div>
              </div>
            ) : (
              <StatusText className="mt-1 text-sm text-amber-900">
                Loading the current server version…
              </StatusText>
            )}
          </div>
        )}
        {saveMessage && (
          <div
            role="alert"
            className={`mb-2 rounded border px-3 py-2 text-sm ${
              saveState === "conflict"
                ? "border-amber-300 bg-amber-50 text-amber-900"
                : "border-red-200 bg-red-50 text-red-800"
            }`}
          >
            {saveMessage}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {saveState === "failed" ? (
            <Button variant="primary" size="md" className="px-4"
              onClick={() => void save()}
              disabled={rubric === null}
            >
              Retry save
            </Button>
          ) : null}
          <span
            className="text-sm"
            aria-live="polite"
            data-testid="save-state"
            data-state={saveState}
          >
            {statusLabel[saveState]}
          </span>
        </div>
      </div>
    </div>
  );
}

export default GradingControls;
