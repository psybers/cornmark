/**
 * Answer groups review UI (P13-01, PLAN.md §5 "Answer groups", Phase 13).
 *
 * Per-question view of similar-answer analysis: candidate groups with
 * labels, member counts, answer crops, recognition evidence, and the
 * six distinct answer states; run lifecycle (start/cancel/retry),
 * staleness notices, and manual group editing (merge/split/move/label/
 * create/finalize/delete) with revision-checked conflicts that preserve local
 * input for explicit resolution (contract §6/§7).
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  answerCropUrl,
  answerRegionPreviewUrl,
  cancelAnswerGroupRun,
  createAnswerGroup,
  deleteAnswerGroup,
  detectAnswerOptionRegions,
  examPacketFileUrl,
  getAnswerGroupRun,
  getAnswerQuestionConfig,
  getCourse,
  getNextUngraded,
  getOutline,
  listAnswerGroupRuns,
  listAnswerGroups,
  listAnswerRecognitions,
  mergeAnswerGroups,
  moveAnswerGroupMember,
  retryAnswerGroupRun,
  splitAnswerGroup,
  startAnswerGroupRun,
  updateAnswerGroup,
  updateAnswerQuestionConfig,
  type AnswerGroup,
  type AnswerGroupRun,
  type AnswerGroupRunListResponse,
  type AnswerOptionRegion,
  type AnswerOptionRegionsDetectResponse,
  type AnswerQuestionConfig,
  type AnswerRecognition,
  type AnswerStatus,
  type InkVariant,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { InkToggle } from "../components/InkToggle";
import { InlineDisclosure } from "../components/InlineDisclosure";
import { ModalDialog } from "../components/ModalDialog";
import { OptionRegionsEditor } from "../components/OptionRegionsEditor";
import { PdfViewerDialog } from "../components/PdfViewerDialog";
import { StatusBadge, type StatusTone } from "../components/StatusBadge";
import { StatusText } from "../components/StatusText";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { applyRangeToggle } from "../lib/rangeSelection";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import {
  sharedGradingPath,
  useSharedGradingRouteKind,
  type SharedGradingRouteKind,
} from "../lib/sharedGradingPaths";
import { formatElapsedTime, formatLocalDateTime } from "../lib/timezone";
import { Button } from "../components/Button";
import { InlineRouterLink } from "../components/InlineLink";

function errorMessage(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

const ACTIVE_RUN_STATUSES = new Set(["queued", "running"]);

// Non-color-only state indicators: icon + text per contract §5.
const STATUS_BADGES: Record<AnswerStatus, { text: string; tone: StatusTone }> = {
  grouped: { text: "Grouped", tone: "info" },
  ungrouped: { text: "Ungrouped", tone: "neutral" },
  blank: { text: "Blank", tone: "neutral" },
  unreadable: { text: "Unreadable", tone: "warning" },
  unsupported: { text: "Unsupported", tone: "info" },
  failed: { text: "Failed", tone: "danger" },

};

/** Comparable answers a reviewer may place into groups (contract §3). */
const GROUPABLE = new Set<AnswerStatus>(["grouped", "ungrouped"]);

function gradingHref(
  courseId: string,
  aid: number,
  routeKind: SharedGradingRouteKind,
  versionId: number,
  questionId: number,
) {
  return `${sharedGradingPath(courseId, aid, routeKind, `grading/${versionId}`)}?question=${questionId}`;
}

export function AnswerGroupsPage() {
  usePageTitle("Answer groups");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const routeKind = useSharedGradingRouteKind();

  const [leafQuestions, setLeafQuestions] = useState<
    { id: number; title: string; points: string | null }[] | null
  >(null);
  const [canEdit, setCanEdit] = useState(false);
  const [config, setConfig] = useState<AnswerQuestionConfig | null>(null);
  const [runs, setRuns] = useState<AnswerGroupRunListResponse["results"] | null>(null);
  const [run, setRun] = useState<AnswerGroupRun | null>(null);
  const [groups, setGroups] = useState<AnswerGroup[] | null>(null);
  const [answers, setAnswers] = useState<AnswerRecognition[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ n: number; text: string }>({ n: 0, text: "" });
  const announce = useCallback((text: string) => {
    setNotice((a) => ({ n: a.n + 1, text }));
  }, []);

  // Editing state — preserved across conflict refreshes for explicit
  // resolution (contract §7; never silently overwritten).
  const [conflict, setConflict] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [looseSelection, setLooseSelection] = useState<Set<number>>(new Set());
  const [otherSelection, setOtherSelection] = useState<Set<number>>(new Set());
  const [mergeSelection, setMergeSelection] = useState<Set<number>>(new Set());
  const [splitSelections, setSplitSelections] = useState<Record<number, Set<number>>>({});
  const [newGroupLabel, setNewGroupLabel] = useState("");
  const [otherGroupLabel, setOtherGroupLabel] = useState("");
  const [mergeLabel, setMergeLabel] = useState("");
  const [splitLabels, setSplitLabels] = useState<Record<number, string>>({});
  const [labelDrafts, setLabelDrafts] = useState<Record<number, string>>({});
  const [ink, setInk] = useState<InkVariant>("");
  const [gradeWarningOpen, setGradeWarningOpen] = useState(false);
  const [gradingExhaustion, setGradingExhaustion] = useState<{
    questionId: number;
    text: string;
  } | null>(null);
  const [gradingNav, setGradingNav] = useState(false);
  // First-visit MC auto-detection note (question-scoped so it never
  // leaks onto another question's config).
  const [autoConfigNote, setAutoConfigNote] = useState<{
    questionId: number;
    text: string;
  } | null>(null);
  const canEditRef = useRef(canEdit);
  useEffect(() => {
    canEditRef.current = canEdit;
  }, [canEdit]);
  // Invalidates in-flight auto-detection when the viewed question (or
  // its data) reloads, so a stale suggestion never lands on the wrong
  // question's config.
  const questionDataSeq = useRef(0);
  // Detection runs at most once per question per mount — run
  // selection/retry reloads must not re-spam the detect endpoint for
  // questions where it finds nothing.
  const autoDetectTried = useRef(new Set<number>());
  // Shift+click range anchors, scoped like the selections they drive.
  const splitAnchors = useRef(new Map<number, number>());
  const looseAnchor = useRef<number | null>(null);
  const otherAnchor = useRef<number | null>(null);

  const questionId = Number(searchParams.get("question") ?? "") || null;
  const runId = Number(searchParams.get("run") ?? "") || null;

  const loadShell = useCallback(async () => {
    if (!courseId || !aid) return;
    const [outline, course] = await Promise.all([
      getOutline(courseId, aid),
      getCourse(courseId),
    ]);
    const all = outline.questions;
    const leaves = all
      .filter((q) => !all.some((c) => c.parent_id === q.id))
      .map((q) => ({ id: q.id, title: q.title, points: q.points }));
    setLeafQuestions(leaves);
    setCanEdit(course.role === "instructor" || course.role === "ta");
  }, [courseId, aid]);

  /**
   * First-visit convenience: probe the blank template region for
   * multiple-choice option boxes and, when a plausible option set is
   * found, save the detected configuration so the reviewer does not
   * have to switch the answer kind by hand. Best-effort — detection
   * needs a single marked region and any failure (or a concurrent
   * config save, resolved by the config CAS) leaves the defaults in
   * place. The saved config stays fully editable; option identifiers
   * come from template-label OCR when available, with generated
   * letters filling any gaps.
   */
  const autoDetectMcConfig = useCallback(
    async (
      cid: string,
      aidNum: number,
      qid: number,
      expectedRevision: number,
      seq: number,
    ) => {
      try {
        const detected = await detectAnswerOptionRegions(cid, aidNum, qid);
        const usable = detected.regions.filter(
          (r) =>
            Array.isArray(r.rect) &&
            r.rect.length === 4 &&
            r.rect.every((v) => typeof v === "number"),
        );
        // Two or more aligned option boxes is the MC signal; a lone
        // ring-like glyph is not enough to override the default, and
        // very large counts are more likely table/rule artifacts than
        // an option list (letters cover A–Z).
        if (usable.length < 2 || usable.length > 26) return;
        const suggested = detected.options;
        const optionIdentifiers =
          suggested.length === usable.length &&
          suggested.every((o) => typeof o === "string" && o.trim().length > 0)
            ? suggested
            : usable.map((_, i) => String.fromCharCode(65 + i));
        const updated = await updateAnswerQuestionConfig(cid, aidNum, qid, {
          expected_revision: expectedRevision,
          answer_kind: "multiple_choice",
          options: optionIdentifiers,
          option_regions: usable,
        });
        if (seq !== questionDataSeq.current) return;
        setConfig(updated);
        setAutoConfigNote({
          questionId: qid,
          text: `Detected ${usable.length} option boxes — this question is now set to multiple choice with the detected option regions. Review the option labels and regions below.`,
        });
        announce("Multiple-choice options detected; answer configuration updated.");
      } catch {
        /* best-effort: defaults remain */
      }
    },
    [announce],
  );

  const loadQuestionData = useCallback(
    async (qid: number) => {
      if (!courseId || !aid) return;
      const seq = ++questionDataSeq.current;
      const [cfg, runList] = await Promise.all([
        getAnswerQuestionConfig(courseId, aid, qid),
        listAnswerGroupRuns(courseId, aid, qid),
      ]);
      setConfig(cfg);
      setRuns(runList.results);
      const wanted =
        runList.results.find((r) => r.id === runId) ?? runList.results[0] ?? null;
      if (wanted) {
        const [detail, groupList, answerList] = await Promise.all([
          getAnswerGroupRun(courseId, aid, wanted.id),
          listAnswerGroups(courseId, aid, wanted.id),
          listAnswerRecognitions(courseId, aid, wanted.id),
        ]);
        setRun(detail);
        setGroups(groupList.results);
        setAnswers(answerList.results);
      } else {
        setRun(null);
        setGroups([]);
        setAnswers([]);
      }
      if (
        !cfg.configured &&
        canEditRef.current &&
        !autoDetectTried.current.has(qid)
      ) {
        autoDetectTried.current.add(qid);
        void autoDetectMcConfig(courseId, aid, qid, cfg.revision, seq);
      }
    },
    [courseId, aid, runId, autoDetectMcConfig],
  );

  const load = useCallback(async () => {
    if (!courseId || !aid) return;
    setLoading(true);
    setError(null);
    try {
      await loadShell();
    } catch (e) {
      setError(errorMessage(e, "Failed to load the course outline."));
      setLoading(false);
      return;
    }
    setLoading(false);
  }, [courseId, aid, loadShell]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Resolve the effective question once the outline is known.
  useEffect(() => {
    if (!leafQuestions || leafQuestions.length === 0 || questionId !== null) return;
    const first = leafQuestions[0].id;
    const next = new URLSearchParams(searchParams);
    next.set("question", String(first));
    setSearchParams(next, { replace: true });
  }, [leafQuestions, questionId, searchParams, setSearchParams]);

  const effectiveQuestionId =
    questionId !== null && leafQuestions?.some((q) => q.id === questionId)
      ? questionId
      : (leafQuestions?.[0]?.id ?? null);

  useEffect(() => {
    if (effectiveQuestionId === null) return;
    void Promise.resolve()
      .then(() => loadQuestionData(effectiveQuestionId))
      .catch((e) => setError(errorMessage(e, "Failed to load answer groups.")));
  }, [effectiveQuestionId, loadQuestionData]);

  // Poll while a run is active so job progress stays live.
  const runActive = run !== null && ACTIVE_RUN_STATUSES.has(run.status);
  useEffect(() => {
    if (!runActive || !courseId || !aid || run === null) return;
    const t = setInterval(() => {
      void Promise.all([
        getAnswerGroupRun(courseId, aid, run.id),
        listAnswerGroups(courseId, aid, run.id),
        listAnswerRecognitions(courseId, aid, run.id),
      ])
        .then(([detail, groupList, answerList]) => {
          setRun(detail);
          setGroups(groupList.results);
          setAnswers(answerList.results);
        })
        .catch(() => undefined);
    }, 3000);
    return () => clearInterval(t);
  }, [runActive, courseId, aid, run]);

  const refreshRunData = useCallback(async () => {
    if (!courseId || !aid || run === null) return;
    const [detail, groupList, answerList] = await Promise.all([
      getAnswerGroupRun(courseId, aid, run.id),
      listAnswerGroups(courseId, aid, run.id),
      listAnswerRecognitions(courseId, aid, run.id),
    ]);
    setRun(detail);
    setGroups(groupList.results);
    setAnswers(answerList.results);
  }, [courseId, aid, run]);

  // Edit selections/drafts are scoped to one run's group ids — drop them
  // when the viewed run changes so stale ids are never submitted. This is
  // the React "adjust state during render" pattern: prev id tracked in
  // state, reset synchronously before the new run's data paints.
  const viewedRunId = run?.id ?? null;
  const [editRunId, setEditRunId] = useState<number | null>(null);
  if (editRunId !== viewedRunId) {
    setEditRunId(viewedRunId);
    setLooseSelection(new Set());
    setOtherSelection(new Set());
    setMergeSelection(new Set());
    setSplitSelections({});
    setSplitLabels({});
    setLabelDrafts({});
    setNewGroupLabel("");
    setOtherGroupLabel("");
    setMergeLabel("");
    setConflict(null);
    setActionError(null);
  }

  // Range anchors reference member ordering of the viewed run — drop
  // them whenever the viewed run changes, alongside the selections.
  useEffect(() => {
    splitAnchors.current.clear();
    looseAnchor.current = null;
    otherAnchor.current = null;
  }, [viewedRunId]);

  /** Run a mutation; on 409 refresh data but keep local input.
   * Returns true only when the mutation succeeded so callers clear
   * drafts/selections exclusively on success (contract §7). */
  const mutate = useCallback(
    async (fn: () => Promise<unknown>, successText: string): Promise<boolean> => {
      if (!courseId || !aid || run === null) return false;
      setBusy(true);
      setActionError(null);
      setConflict(null);
      try {
        await fn();
        await refreshRunData();
        announce(successText);
        return true;
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          // Changed since load: refresh the lists, keep every local
          // input (selections, drafts) so the reviewer can re-apply.
          setConflict(
            "These groups changed since this page loaded. The lists below were refreshed — your selections and text are kept; apply the action again.",
          );
          try {
            await refreshRunData();
          } catch {
            /* refresh failure surfaces on next load */
          }
        } else {
          setActionError(errorMessage(e, "The change could not be saved."));
        }
        return false;
      } finally {
        setBusy(false);
      }
    },
    [courseId, aid, run, refreshRunData, announce],
  );

  const revisionMap = useCallback(
    (ids: number[]): Record<string, number> => {
      const map: Record<string, number> = {};
      for (const g of groups ?? []) {
        if (ids.includes(g.id)) map[String(g.id)] = g.revision;
      }
      return map;
    },
    [groups],
  );

  const memberGroupOf = useCallback(
    (versionId: number): AnswerGroup | undefined =>
      (groups ?? []).find((g) => g.members.some((m) => m.submission_version_id === versionId)),
    [groups],
  );

  function selectQuestion(qid: number) {
    const next = new URLSearchParams(searchParams);
    next.set("question", String(qid));
    next.delete("run");
    setSearchParams(next);
  }

  function selectRun(rid: number) {
    const next = new URLSearchParams(searchParams);
    next.set("run", String(rid));
    setSearchParams(next);
  }

  async function handleStartRun() {
    if (!courseId || !aid || effectiveQuestionId === null) return;
    setBusy(true);
    setActionError(null);
    try {
      const created = await startAnswerGroupRun(courseId, aid, effectiveQuestionId);
      const next = new URLSearchParams(searchParams);
      next.set("run", String(created.id));
      setSearchParams(next);
      announce("Answer analysis started.");
      await loadQuestionData(effectiveQuestionId);
    } catch (e) {
      setActionError(errorMessage(e, "Could not start the analysis."));
    } finally {
      setBusy(false);
    }
  }

  async function handleRunAction(action: "cancel" | "retry") {
    if (!courseId || !aid || run === null) return;
    setBusy(true);
    setActionError(null);
    try {
      if (action === "cancel") {
        await cancelAnswerGroupRun(courseId, aid, run.id);
        announce("Analysis cancelled.");
      } else {
        const created = await retryAnswerGroupRun(courseId, aid, run.id);
        const next = new URLSearchParams(searchParams);
        next.set("run", String(created.id));
        setSearchParams(next);
        announce("Analysis re-queued as a new run.");
      }
      await loadQuestionData(effectiveQuestionId ?? 0);
    } catch (e) {
      setActionError(errorMessage(e, `Could not ${action} the run.`));
    } finally {
      setBusy(false);
    }
  }

  // --- editing handlers -------------------------------------------------------

  function handleCreateGroup() {
    const vids = [...looseSelection];
    if (vids.length === 0 || !courseId || !aid || run === null) return;
    void mutate(
      () =>
        createAnswerGroup(courseId, aid, run.id, {
          label: newGroupLabel,
          submission_version_ids: vids,
        }),
      "Manual group created.",
    ).then((ok) => {
      if (!ok) return;
      setLooseSelection(new Set());
      looseAnchor.current = null;
      setNewGroupLabel("");
    });
  }

  function handleSaveLabel(group: AnswerGroup) {
    const label = labelDrafts[group.id] ?? group.label;
    if (!courseId || !aid || run === null) return;
    void mutate(
      () =>
        updateAnswerGroup(courseId, aid, run.id, group.id, {
          expected_revision: group.revision,
          label,
        }),
      "Group label saved.",
    );
  }

  function handleToggleFinalize(group: AnswerGroup) {
    if (!courseId || !aid || run === null) return;
    void mutate(
      () =>
        updateAnswerGroup(courseId, aid, run.id, group.id, {
          expected_revision: group.revision,
          finalized: !group.finalized,
        }),
      group.finalized ? "Group unfinalized." : "Group finalized.",
    );
  }

  function handleDeleteGroup(group: AnswerGroup): Promise<boolean> {
    if (!courseId || !aid || run === null) return Promise.resolve(false);
    return mutate(
      () =>
        deleteAnswerGroup(courseId, aid, run.id, group.id, {
          expected_revision: group.revision,
        }),
      "Group deleted; its answers moved to Other answers.",
    ).then((ok) => {
      if (!ok) return false;
      setMergeSelection((s) => {
        const next = new Set(s);
        next.delete(group.id);
        return next;
      });
      setSplitSelections((s) => {
        const next = { ...s };
        delete next[group.id];
        return next;
      });
      splitAnchors.current.delete(group.id);
      setSplitLabels((s) => {
        const next = { ...s };
        delete next[group.id];
        return next;
      });
      setLabelDrafts((s) => {
        const next = { ...s };
        delete next[group.id];
        return next;
      });
      return true;
    });
  }

  function handleMerge() {
    const ids = [...mergeSelection];
    if (ids.length < 2 || !courseId || !aid || run === null) return;
    void mutate(
      () =>
        mergeAnswerGroups(courseId, aid, run.id, {
          group_ids: ids,
          expected_revisions: revisionMap(ids),
          ...(mergeLabel.trim() ? { label: mergeLabel.trim() } : {}),
        }),
      "Groups merged.",
    ).then((ok) => {
      if (!ok) return;
      setMergeSelection(new Set());
      setMergeLabel("");
    });
  }

  function handleSplit(group: AnswerGroup) {
    const vids = [...(splitSelections[group.id] ?? [])];
    if (vids.length === 0 || !courseId || !aid || run === null) return;
    void mutate(
      () =>
        splitAnswerGroup(courseId, aid, run.id, group.id, {
          expected_revision: group.revision,
          submission_version_ids: vids,
          label: splitLabels[group.id] ?? "",
        }),
      "Group split.",
    ).then((ok) => {
      if (!ok) return;
      setSplitSelections((s) => ({ ...s, [group.id]: new Set() }));
      setSplitLabels((s) => ({ ...s, [group.id]: "" }));
      splitAnchors.current.delete(group.id);
    });
  }

  function handleBulkMove(
    versionIds: number[],
    targetGroupId: number | null,
    sourceGroupId: number | null,
  ) {
    if (!courseId || !aid || run === null || versionIds.length === 0) return;
    const touched = [sourceGroupId, targetGroupId].filter(
      (v): v is number => typeof v === "number",
    );
    void mutate(
      () =>
        moveAnswerGroupMember(courseId, aid, run.id, {
          submission_version_ids: versionIds,
          target_group_id: targetGroupId,
          expected_revisions: revisionMap(touched),
        }),
      "Answers moved.",
    ).then((ok) => {
      if (!ok) return;
      if (sourceGroupId !== null) {
        setSplitSelections((s) => ({ ...s, [sourceGroupId]: new Set() }));
        setSplitLabels((s) => ({ ...s, [sourceGroupId]: "" }));
        splitAnchors.current.delete(sourceGroupId);
      }
      setLooseSelection(new Set());
      looseAnchor.current = null;
      setOtherSelection(new Set());
      otherAnchor.current = null;
      setOtherGroupLabel("");
    });
  }

  function handleCreateOtherGroup() {
    const vids = [...otherSelection];
    if (vids.length === 0 || !courseId || !aid || run === null) return;
    void mutate(
      () =>
        createAnswerGroup(courseId, aid, run.id, {
          label: otherGroupLabel,
          submission_version_ids: vids,
        }),
      "Manual group created.",
    ).then((ok) => {
      if (!ok) return;
      setOtherSelection(new Set());
      otherAnchor.current = null;
      setOtherGroupLabel("");
    });
  }

  function handleMove(versionId: number, targetGroupId: number | null) {
    if (!courseId || !aid || run === null) return;
    const source = memberGroupOf(versionId);
    const touched = [source?.id, targetGroupId].filter(
      (v): v is number => typeof v === "number",
    );
    void mutate(
      () =>
        moveAnswerGroupMember(courseId, aid, run.id, {
          submission_version_id: versionId,
          target_group_id: targetGroupId,
          expected_revisions: revisionMap(touched),
        }),
      targetGroupId === null ? "Answer ungrouped." : "Answer moved.",
    );
  }

  const unfinalizedCount = useMemo(
    () => (groups ?? []).filter((g) => !g.finalized).length,
    [groups],
  );

  async function proceedToGrading() {
    if (!courseId || !aid || effectiveQuestionId === null) return;
    setGradingNav(true);
    setActionError(null);
    setGradingExhaustion(null);
    try {
      const target = await getNextUngraded(courseId, aid, effectiveQuestionId);
      if (target.exhausted) {
        const claimed = target.claimed_ungraded_count ?? 0;
        const text =
          claimed > 0
            ? `No unclaimed ungraded work remains for this question. ${claimed} ungraded ${
                claimed === 1 ? "cell is" : "cells are"
              } currently claimed by other graders.`
            : "All submissions are graded for this question.";
        setGradingExhaustion({ questionId: effectiveQuestionId, text });
        return;
      }
      navigate(
        `${sharedGradingPath(courseId, aid, routeKind, `grading/${target.version_id}`)}` +
          `?question=${target.question_id}`,
      );
    } catch (e) {
      setActionError(errorMessage(e, "Could not open the grading workspace."));
    } finally {
      setGradingNav(false);
    }
  }

  function handleGradeQuestion() {
    if (unfinalizedCount > 0) {
      setGradeWarningOpen(true);
      return;
    }
    void proceedToGrading();
  }

  async function handleSaveConfig(form: {
    answer_kind: "short_answer" | "multiple_choice";
    options: string;
    option_regions: AnswerOptionRegion[];
    allow_multiple: boolean;
    case_policy: "fold" | "preserve";
  }) {
    if (!courseId || !aid || effectiveQuestionId === null || config === null) return;
    setBusy(true);
    setActionError(null);
    try {
      const updated = await updateAnswerQuestionConfig(courseId, aid, effectiveQuestionId, {
        expected_revision: config.revision,
        answer_kind: form.answer_kind,
        options: form.options
          .split(",")
          .map((o) => o.trim())
          .filter(Boolean),
        option_regions:
          form.answer_kind === "multiple_choice" ? form.option_regions : [],
        allow_multiple: form.allow_multiple,
        case_policy: form.case_policy,
      });
      setConfig(updated);
      setAutoConfigNote(null);
      announce("Answer configuration saved. Affected runs are now stale.");
    } catch (e) {
      setActionError(errorMessage(e, "Could not save the configuration."));
    } finally {
      setBusy(false);
    }
  }

  async function handleDetectRegions(): Promise<AnswerOptionRegionsDetectResponse> {
    if (!courseId || !aid || effectiveQuestionId === null) {
      return { regions: [], options: [], detected_options: 0 };
    }
    return detectAnswerOptionRegions(courseId, aid, effectiveQuestionId);
  }

  // --- derived views ------------------------------------------------------------

  const groupedVersionIds = useMemo(() => {
    const ids = new Set<number>();
    for (const g of groups ?? []) {
      for (const m of g.members) ids.add(m.submission_version_id);
    }
    return ids;
  }, [groups]);

  const looseAnswers = useMemo(
    () =>
      (answers ?? []).filter(
        (a) =>
          GROUPABLE.has(a.status) &&
          (!groupedVersionIds.has(a.submission_version_id) ||
            a.status === "ungrouped"),
      ),
    [answers, groupedVersionIds],
  );

  const nonGroupableAnswers = useMemo(
    () => (answers ?? []).filter((a) => !GROUPABLE.has(a.status)),
    [answers],
  );

  // Group edits are rejected server-side while a run is queued/running
  // (proposals are still repartitioning); mirror that here so reviewers
  // never submit an edit guaranteed to conflict.
  const groupsEditable = canEdit && !runActive;

  function toggleSplitSelection(group: AnswerGroup, vid: number, shiftKey: boolean) {
    const orderedIds = group.members.map((m) => m.submission_version_id);
    const res = applyRangeToggle(
      orderedIds,
      splitSelections[group.id] ?? new Set<number>(),
      splitAnchors.current.get(group.id) ?? null,
      vid,
      shiftKey,
    );
    if (res.anchor === null) splitAnchors.current.delete(group.id);
    else splitAnchors.current.set(group.id, res.anchor);
    setSplitSelections((s) => ({ ...s, [group.id]: res.next }));
  }

  function toggleLooseSelection(vid: number, shiftKey: boolean) {
    // Range domain matches the clickable domain: only ungrouped rows
    // render a selection checkbox.
    const orderedIds = looseAnswers
      .filter((a) => groupsEditable && a.status === "ungrouped")
      .map((a) => a.submission_version_id);
    const res = applyRangeToggle(
      orderedIds,
      looseSelection,
      looseAnchor.current,
      vid,
      shiftKey,
    );
    looseAnchor.current = res.anchor;
    setLooseSelection(res.next);
  }

  function toggleOtherSelection(vid: number, shiftKey: boolean) {
    const orderedIds = nonGroupableAnswers.map((a) => a.submission_version_id);
    const res = applyRangeToggle(
      orderedIds,
      otherSelection,
      otherAnchor.current,
      vid,
      shiftKey,
    );
    otherAnchor.current = res.anchor;
    setOtherSelection(res.next);
  }

  if (error && !leafQuestions) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (loading || leafQuestions === null) {
    return <LoadingState label="Loading answer groups…" />;
  }
  if (leafQuestions.length === 0) {
    return (
      <EmptyState
        title="No questions yet"
        description="Build the exam outline before reviewing answer groups."
      />
    );
  }

  return (
    <div className="space-y-5">
      <div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <Button variant="text" size="sm"
            type="button"
            disabled={gradingNav || effectiveQuestionId === null}
            onClick={handleGradeQuestion}
              className="ml-auto">
            {gradingNav ? "Opening grading…" : "Grade this question →"}
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="mt-1 text-2xl font-bold">Answer groups</h1>
          <HelpLink {...STAFF_HELP.answerGroups} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Similar-answer review for uploaded exams. Groups are proposals until
          finalized; every answer stays visible in exactly one state.
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <label className="min-w-0 max-w-full text-sm">
          <span className="font-medium text-slate-700">Question</span>
          <select
            className="mt-1 block min-w-0 max-w-full rounded border border-slate-300 px-2 py-1"
            value={effectiveQuestionId ?? ""}
            onChange={(e) => selectQuestion(Number(e.target.value))}
            aria-label="Question"
          >
            {leafQuestions.map((q) => (
              <option key={q.id} value={q.id}>
                {q.title}
              </option>
            ))}
          </select>
        </label>
        {runs && runs.length > 0 ? (
          <label className="min-w-0 max-w-full text-sm">
            <span className="font-medium text-slate-700">Analysis run</span>
            <select
              className="mt-1 block min-w-0 max-w-full rounded border border-slate-300 px-2 py-1"
              value={run?.id ?? ""}
              onChange={(e) => selectRun(Number(e.target.value))}
              aria-label="Analysis run"
            >
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  Run {r.id} — {r.status}
                  {r.stale ? " (stale)" : ""} — {formatLocalDateTime(r.created_at)}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {canEdit ? (
          <Button
            variant="primary"
            size="md"
            type="button"
            disabled={busy}
            onClick={() => void handleStartRun()}
          >
            Run analysis
          </Button>
        ) : null}
        <InkToggle value={ink} onChange={setInk} />
      </div>

      {courseId && aid && effectiveQuestionId !== null ? (
        <TemplateQuestionCrop
          key={effectiveQuestionId}
          url={answerRegionPreviewUrl(courseId, aid, effectiveQuestionId)}
          title={
            leafQuestions.find((q) => q.id === effectiveQuestionId)?.title ??
            `Question ${effectiveQuestionId}`
          }
        />
      ) : null}

      {actionError ? (
        <InlineError>{actionError}</InlineError>
      ) : null}
      {conflict ? (
        <div
          role="alert"
          className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900"
        >
          {conflict}
        </div>
      ) : null}
      <StatusText className="text-sm text-amber-800">
        {gradingExhaustion?.questionId === effectiveQuestionId
          ? gradingExhaustion.text
          : null}
      </StatusText>
      <p aria-live="polite" className="sr-only" data-testid="groups-announcement">
        {notice.text}
      </p>

      {run === null ? (
        <EmptyState
          title="No analysis yet"
          description="Configure the answer kind and option regions below, then run an analysis to propose similar-answer groups. Manual grouping is also available after the first run."
        />
      ) : (
        <RunPanel
          run={run}
          canControlRuns={canEdit}
          busy={busy}
          onCancel={() => void handleRunAction("cancel")}
          onRetry={() => void handleRunAction("retry")}
        />
      )}

      {autoConfigNote !== null && autoConfigNote.questionId === effectiveQuestionId ? (
        <StatusText className="rounded border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-900">
          {autoConfigNote.text}
        </StatusText>
      ) : null}

      {config !== null ? (
        <ConfigSection
          key={`${effectiveQuestionId}:${config.revision}:${config.configured}`}
          config={config}
          canEdit={canEdit}
          busy={busy}
          regionPreviewUrl={
            courseId && aid && effectiveQuestionId !== null
              ? answerRegionPreviewUrl(courseId, aid, effectiveQuestionId)
              : null
          }
          onDetectRegions={handleDetectRegions}
          onSave={(form) => void handleSaveConfig(form)}
          open={
            autoConfigNote !== null && autoConfigNote.questionId === effectiveQuestionId
          }
        />
      ) : null}

      {run !== null && groups !== null && answers !== null ? (
        <>
          {mergeSelection.size >= 2 ? (
            <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded border border-slate-300 bg-slate-50 px-3 py-2 text-sm shadow-md">
              <span>{mergeSelection.size} groups selected to merge.</span>
              <input
                type="text"
                value={mergeLabel}
                onChange={(e) => setMergeLabel(e.target.value)}
                placeholder="Merged group label (optional)"
                aria-label="Merged group label"
                className="rounded border border-slate-300 px-2 py-1"
              />
              <Button
                variant="primary"
                size="sm"
                type="button"
                disabled={busy}
                onClick={handleMerge}
              >
                Merge selected
              </Button>
              <Button variant="subtle" size="sm"
                type="button"
                onClick={() => setMergeSelection(new Set())}
              >
                Clear
              </Button>
            </div>
          ) : null}

          <section aria-label="Answer groups" className="space-y-3">
            <p className="text-xs text-slate-600">
              Answer crop images show handwritten student work, which has no
              faithful text transcription. The machine-recognized text beside
              some crops is best-effort grouping evidence, not a reliable
              transcript. Open a crop to view it in the full submission page;
              the grading workspace also offers a best-effort text transcript
              of each scanned page.
            </p>
            {groups.length === 0 ? (
              <EmptyState
                title="No groups yet"
                description="Machine proposals appear when the analysis finishes; you can also create manual groups from ungrouped answers below."
              />
            ) : (
              groups.map((g) => (
                <GroupCard
                  key={g.id}
                  group={g}
                  groups={groups}
                  run={run}
                  courseId={courseId!}
                  aid={aid}
                  questionId={effectiveQuestionId!}
                  answers={answers}
                  canEdit={groupsEditable}
                  ink={ink}
                  busy={busy}
                  mergeChecked={mergeSelection.has(g.id)}
                  onToggleMerge={() =>
                    setMergeSelection((s) => {
                      const next = new Set(s);
                      if (next.has(g.id)) next.delete(g.id);
                      else next.add(g.id);
                      return next;
                    })
                  }
                  splitSelection={splitSelections[g.id] ?? new Set()}
                  onToggleSplitMember={(vid, shift) =>
                    toggleSplitSelection(g, vid, shift)
                  }
                  splitLabel={splitLabels[g.id] ?? ""}
                  onSplitLabel={(v) => setSplitLabels((s) => ({ ...s, [g.id]: v }))}
                  onSplit={() => handleSplit(g)}
                  labelDraft={labelDrafts[g.id] ?? g.label}
                  onLabelDraft={(v) => setLabelDrafts((s) => ({ ...s, [g.id]: v }))}
                  onSaveLabel={() => handleSaveLabel(g)}
                  onToggleFinalize={() => handleToggleFinalize(g)}
                  onDeleteGroup={handleDeleteGroup}
                  onMove={handleMove}
                  onMoveSelected={(targetGroupId) =>
                    handleBulkMove(
                      [...(splitSelections[g.id] ?? [])],
                      targetGroupId,
                      g.id,
                    )
                  }
                />
              ))
            )}
          </section>

          <section aria-label="Other answers" className="space-y-3">
            <h2 className="text-lg font-semibold">Other answers</h2>
            <p className="text-sm text-slate-600">
              Ungrouped and non-comparable answers stay visible here. Select
              answers to create a manual group or move them into an existing
              one, individually or in bulk. Shift+click selects a range.
            </p>

            {looseAnswers.length > 0 ? (
              <div className="rounded-lg border border-slate-200 bg-white p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={newGroupLabel}
                    onChange={(e) => setNewGroupLabel(e.target.value)}
                    placeholder="New group label (optional)"
                    aria-label="New group label"
                    className="rounded border border-slate-300 px-2 py-1 text-sm"
                  />
                  <Button
                    variant="primary"
                    size="sm"
                    type="button"
                    disabled={busy || looseSelection.size === 0 || !groupsEditable}
                    onClick={handleCreateGroup}
                  >
                    Create group from {looseSelection.size} selected
                  </Button>
                </div>
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <BulkMoveSelect
                    groups={groups}
                    includeUngrouped={false}
                    disabled={
                      busy || looseSelection.size === 0 || !groupsEditable || groups.length === 0
                    }
                    ariaLabel="Move selected answers to group"
                    onPick={(targetGroupId) => {
                      if (targetGroupId !== null) {
                        handleBulkMove([...looseSelection], targetGroupId, null);
                      }
                    }}
                  />
                </div>
                <ul className="divide-y divide-slate-100">
                  {looseAnswers.map((a) => (
                    <AnswerRow
                      key={a.id}
                      answer={a}
                      run={run}
                      courseId={courseId!}
                      aid={aid}
                      questionId={effectiveQuestionId!}
                      groups={groups}
                      canEdit={groupsEditable}
                      ink={ink}
                      selectable={groupsEditable && a.status === "ungrouped"}
                      selected={looseSelection.has(a.submission_version_id)}
                      onToggleSelect={(shift) =>
                        toggleLooseSelection(a.submission_version_id, shift)
                      }
                      onMove={handleMove}
                    />
                  ))}
                </ul>
              </div>
            ) : null}

            {nonGroupableAnswers.length > 0 ? (
              <div className="rounded-lg border border-slate-200 bg-white p-3">
                <h3 className="mb-2 text-sm font-semibold text-slate-700">
                  Not comparable ({nonGroupableAnswers.length})
                </h3>
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={otherGroupLabel}
                    onChange={(e) => setOtherGroupLabel(e.target.value)}
                    placeholder="New group label (optional)"
                    aria-label="New group label for selected answers"
                    className="rounded border border-slate-300 px-2 py-1 text-sm"
                  />
                  <Button
                    variant="primary"
                    size="sm"
                    type="button"
                    disabled={busy || otherSelection.size === 0 || !groupsEditable}
                    onClick={handleCreateOtherGroup}
                    aria-label={`Create group from ${otherSelection.size} selected non-comparable answers`}
                  >
                    Create group from {otherSelection.size} selected
                  </Button>
                </div>
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <BulkMoveSelect
                    groups={groups}
                    includeUngrouped={false}
                    disabled={
                      busy ||
                      otherSelection.size === 0 ||
                      !groupsEditable ||
                      groups.length === 0
                    }
                    ariaLabel="Move selected non-comparable answers to group"
                    onPick={(targetGroupId) => {
                      if (targetGroupId !== null) {
                        handleBulkMove([...otherSelection], targetGroupId, null);
                      }
                    }}
                  />
                </div>
                <ul className="divide-y divide-slate-100">
                  {nonGroupableAnswers.map((a) => (
                    <AnswerRow
                      key={a.id}
                      answer={a}
                      run={run}
                      courseId={courseId!}
                      aid={aid}
                      questionId={effectiveQuestionId!}
                      groups={groups}
                      canEdit={groupsEditable}
                      ink={ink}
                      selectable={groupsEditable}
                      selected={otherSelection.has(a.submission_version_id)}
                      selectLabel={`Select ${a.student_name ?? "answer"} for bulk move`}
                      onToggleSelect={(shift) =>
                        toggleOtherSelection(a.submission_version_id, shift)
                      }
                      onMove={handleMove}
                    />
                  ))}
                </ul>
              </div>
            ) : null}
          </section>
        </>
      ) : null}

      {gradeWarningOpen ? (
        <ModalDialog
          ariaLabelledBy="grade-warning-title"
          className="w-full max-w-sm p-5 shadow-lg"
          onClose={() => setGradeWarningOpen(false)}
        >
          <h2 id="grade-warning-title" className="text-base font-semibold text-slate-900">
            Some groups are not finalized
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            {unfinalizedCount} group{unfinalizedCount === 1 ? " is" : "s are"}{" "}
            still unfinalized. The grading workspace presents finalized
            groups as a unit, so grading now may not reflect your latest
            grouping.
          </p>
          <div className="mt-4 flex justify-end gap-2">
            <Button
              variant="secondary"
              size="md"
              type="button"
              onClick={() => setGradeWarningOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              size="md"
              type="button"
              disabled={gradingNav}
              onClick={() => {
                setGradeWarningOpen(false);
                void proceedToGrading();
              }}
            >
              Grade anyway
            </Button>
          </div>
        </ModalDialog>
      ) : null}
    </div>
  );
}

// --- Template question crop ------------------------------------------------------

function TemplateQuestionCrop({ url, title }: { url: string; title: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <p className="rounded-lg border border-dashed border-slate-300 bg-white px-3 py-2 text-sm text-slate-600">
        No template crop is available for this question.
      </p>
    );
  }
  return (
    <div className="flex max-w-3xl items-start gap-3 rounded-lg border border-slate-200 bg-white p-3">
      <div className="min-w-0">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
          Template crop
        </p>
        <p className="mt-0.5 break-words text-sm font-medium text-slate-800">{title}</p>
      </div>
      <img
        src={url}
        alt={`Blank template region for ${title}`}
        className="max-h-32 w-auto max-w-full rounded border border-slate-200 object-contain"
        loading="lazy"
        onError={() => setFailed(true)}
      />
    </div>
  );
}

// --- Run panel -----------------------------------------------------------------

function RunPanel({
  run,
  canControlRuns,
  busy,
  onCancel,
  onRetry,
}: {
  run: AnswerGroupRun;
  canControlRuns: boolean;
  busy: boolean;
  onCancel: () => void;
  onRetry: () => void;
}) {
  const active = ACTIVE_RUN_STATUSES.has(run.status);
  const progress =
    run.total_answers > 0
      ? `${run.processed_answers}/${run.total_answers} answers`
      : "no answers";
  const elapsed = run.finished_at ? formatElapsedTime(run.created_at, run.finished_at) : "";
  return (
    <section
      aria-label="Analysis run"
      className="rounded-lg border border-slate-200 bg-white p-3 text-sm"
    >
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-medium">Run {run.id}</span>
        <StatusText
          as="span"
          tone={run.status === "failed" || run.status === "cancelled" ? "assertive" : "polite"}
        >
          <StatusBadge
            state={run.status}
            tone={
              run.status === "succeeded"
                ? "success"
                : run.status === "failed" || run.status === "cancelled"
                  ? "danger"
                  : "info"
            }
          >
            {run.status}
          </StatusBadge>
        </StatusText>
        <span className="text-slate-600">{progress} processed</span>
        {run.job ? (
          <span className="text-slate-600">
            job {run.job.completed_items}/{run.job.total_items} items
          </span>
        ) : null}
        {canControlRuns && active ? (
          <Button variant="secondary" size="xs" className="py-1 border-red-300 text-red-800 hover:bg-red-50"
            disabled={busy}
            onClick={onCancel}
          >
            Cancel run
          </Button>
        ) : null}
        {canControlRuns && (run.status === "failed" || run.status === "cancelled") ? (
          <Button
            variant="secondary"
            size="xs"
            type="button"
            disabled={busy}
            onClick={onRetry}
          >
            Retry as new run
          </Button>
        ) : null}
      </div>
      {active ? (
        <p className="mt-2 text-sky-800">
          <StatusText as="span" className="inline">
            Analysis in progress.
          </StatusText>{" "}
          {progress} This view refreshes automatically.
        </p>
      ) : null}
      {run.stale || (run.stale_reasons?.length ?? 0) > 0 ? (
        <StatusText className="mt-2 rounded bg-amber-50 px-2 py-1 text-amber-900">
          Stale run
          {run.stale_reasons && run.stale_reasons.length > 0
            ? `: ${run.stale_reasons.join(", ").replaceAll("_", " ")}`
            : run.stale_reason
              ? `: ${run.stale_reason.replaceAll(",", ", ").replaceAll("_", " ")}`
              : ""}
          . Results are preserved but may not reflect current submissions,
          templates, or configuration — run a new analysis for current data.
        </StatusText>
      ) : null}
      {run.error ? (
        <StatusText tone="assertive" className="mt-2 text-red-700">
          {run.error}
        </StatusText>
      ) : null}
      <p className="mt-1 text-xs text-slate-600">
        Requested{run.requested_by_name ? ` by ${run.requested_by_name}` : ""} on{" "}
        <time dateTime={run.created_at}>{formatLocalDateTime(run.created_at)}</time>
        {run.finished_at ? (
          <>
            {" · Finished on "}
            <time dateTime={run.finished_at}>{formatLocalDateTime(run.finished_at)}</time>
            {elapsed ? ` · Time taken ${elapsed}` : ""}
          </>
        ) : null}
      </p>
    </section>
  );
}

// --- Config section -------------------------------------------------------------

type ConfigFormState = {
  answer_kind: "short_answer" | "multiple_choice";
  options: string;
  option_regions: AnswerOptionRegion[];
  allow_multiple: boolean;
  case_policy: "fold" | "preserve";
};

function storedOptionRegions(config: AnswerQuestionConfig | null): AnswerOptionRegion[] {
  return (config?.option_regions ?? [])
    .map((r) => (r as { rect?: unknown }).rect)
    .filter(
      (rect): rect is number[] =>
        Array.isArray(rect) &&
        rect.length === 4 &&
        rect.every((v) => typeof v === "number"),
    )
    .map((rect) => ({ rect }));
}

function ConfigSection({
  config,
  canEdit,
  busy,
  regionPreviewUrl,
  onDetectRegions,
  onSave,
  open,
}: {
  config: AnswerQuestionConfig | null;
  canEdit: boolean;
  busy: boolean;
  regionPreviewUrl: string | null;
  onDetectRegions: () => Promise<AnswerOptionRegionsDetectResponse>;
  onSave: (form: ConfigFormState) => void;
  open?: boolean;
}) {
  const [form, setForm] = useState<ConfigFormState>(() => ({
    answer_kind: (config?.answer_kind ?? "short_answer") as ConfigFormState["answer_kind"],
    options: (config?.options ?? []).join(", "),
    option_regions: storedOptionRegions(config),
    allow_multiple: config?.allow_multiple ?? false,
    case_policy: (config?.case_policy ?? "fold") as ConfigFormState["case_policy"],
  }));
  const optionList = form.options
    .split(",")
    .map((o) => o.trim())
    .filter(Boolean);
  // Detect may suggest identifiers, but must not clobber ones the
  // instructor typed themselves.
  const optionsEditedRef = useRef(false);

  async function handleDetect(): Promise<AnswerOptionRegion[]> {
    const detected = await onDetectRegions();
    if (
      !optionsEditedRef.current &&
      detected.detected_options > 0 &&
      detected.options.length === detected.regions.length
    ) {
      setForm((current) => ({ ...current, options: detected.options.join(", ") }));
    }
    return detected.regions;
  }

  if (!config) return null;
  return (
    <details
      open={open}
      className="rounded-lg border border-slate-200 bg-white p-3 text-sm"
    >
      <summary className="cursor-pointer py-1 font-medium">
        Answer configuration
        <span className="ml-2 text-xs font-normal text-slate-600">
          {config.answer_kind === "multiple_choice" ? "Multiple choice" : "Short answer"}
          {config.configured ? "" : " (defaults)"}
        </span>
      </summary>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="text-sm">
          <span className="font-medium text-slate-700">Answer kind</span>
          <select
            className="mt-1 block w-full rounded border border-slate-300 px-2 py-1"
            value={form.answer_kind}
            disabled={!canEdit}
            onChange={(e) =>
              setForm({
                ...form,
                answer_kind: e.target.value as "short_answer" | "multiple_choice",
              })
            }
          >
            <option value="short_answer">Short answer</option>
            <option value="multiple_choice">Multiple choice</option>
          </select>
        </label>
        <label className="text-sm">
          <span className="font-medium text-slate-700">Case policy</span>
          <select
            className="mt-1 block w-full rounded border border-slate-300 px-2 py-1"
            value={form.case_policy}
            disabled={!canEdit}
            onChange={(e) =>
              setForm({ ...form, case_policy: e.target.value as "fold" | "preserve" })
            }
          >
            <option value="fold">Case-insensitive</option>
            <option value="preserve">Case-sensitive</option>
          </select>
        </label>
        {form.answer_kind === "multiple_choice" ? (
          <label className="text-sm sm:col-span-2">
            <span className="font-medium text-slate-700">
              Option identifiers (comma-separated)
            </span>
            <input
              type="text"
              value={form.options}
              disabled={!canEdit}
              onChange={(e) => {
                optionsEditedRef.current = true;
                setForm({ ...form, options: e.target.value });
              }}
              placeholder="A, B, C, D"
              className="mt-1 block w-full rounded border border-slate-300 px-2 py-1"
            />
          </label>
        ) : null}
        {form.answer_kind === "multiple_choice" ? (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={form.allow_multiple}
              disabled={!canEdit}
              onChange={(e) => setForm({ ...form, allow_multiple: e.target.checked })}
            />
            Allow multiple selections
          </label>
        ) : null}
        {form.answer_kind === "multiple_choice" ? (
          <div className="sm:col-span-2">
            <span className="font-medium text-slate-700">Option mark regions</span>
            {regionPreviewUrl ? (
              <OptionRegionsEditor
                previewUrl={regionPreviewUrl}
                regions={form.option_regions}
                optionLabels={optionList}
                disabled={!canEdit || busy}
                onChange={(regions) =>
                  setForm((current) => ({ ...current, option_regions: regions }))
                }
                onDetect={handleDetect}
              />
            ) : (
              <p className="mt-1 text-xs text-slate-600">
                Mark the question's region on the exam template before editing option
                regions.
              </p>
            )}
          </div>
        ) : null}
      </div>
      {canEdit ? (
        <Button
          variant="primary"
          size="md"
          className="mt-3"
          type="button"
          disabled={busy}
          onClick={() => onSave(form)}
        >
          Save configuration
        </Button>
      ) : null}
      <p className="mt-2 text-xs text-slate-600">
        Configuration changes mark affected runs stale; runs keep the values
        they were analyzed under.
      </p>
    </details>
  );
}

// --- Group card -----------------------------------------------------------------

function GroupCard({
  group,
  groups,
  run,
  courseId,
  aid,
  questionId,
  answers,
  canEdit,
  ink,
  busy,
  mergeChecked,
  onToggleMerge,
  splitSelection,
  onToggleSplitMember,
  splitLabel,
  onSplitLabel,
  onSplit,
  labelDraft,
  onLabelDraft,
  onSaveLabel,
  onToggleFinalize,
  onDeleteGroup,
  onMove,
  onMoveSelected,
}: {
  group: AnswerGroup;
  groups: AnswerGroup[];
  run: AnswerGroupRun;
  courseId: string;
  aid: number;
  questionId: number;
  answers: AnswerRecognition[];
  canEdit: boolean;
  ink: InkVariant;
  busy: boolean;
  mergeChecked: boolean;
  onToggleMerge: () => void;
  splitSelection: Set<number>;
  onToggleSplitMember: (vid: number, shiftKey: boolean) => void;
  splitLabel: string;
  onSplitLabel: (v: string) => void;
  onSplit: () => void;
  labelDraft: string;
  onLabelDraft: (v: string) => void;
  onSaveLabel: () => void;
  onToggleFinalize: () => void;
  onDeleteGroup: (group: AnswerGroup) => Promise<boolean>;
  onMove: (versionId: number, targetGroupId: number | null) => void;
  onMoveSelected: (targetGroupId: number | null) => void;
}) {
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const recognitionByVersion = useMemo(() => {
    const map = new Map<number, AnswerRecognition>();
    for (const a of answers) map.set(a.submission_version_id, a);
    return map;
  }, [answers]);

  return (
    <article
      className="rounded-lg border border-slate-200 bg-white p-3"
      aria-label={`Group ${group.label || group.id}`}
    >
      <header className="flex flex-wrap items-center gap-2">
        {canEdit ? (
          <input
            type="checkbox"
            checked={mergeChecked}
            onChange={onToggleMerge}
            aria-label={`Select group ${group.label || group.id} for merge`}
            className="h-6 w-6"
          />
        ) : null}
        <span className="text-sm font-semibold">
          {group.label || `Group ${group.id}`}
        </span>
        <span
          className={`rounded px-2 py-0.5 text-xs font-medium ${
            group.origin === "machine"
              ? "bg-violet-100 text-violet-900"
              : "bg-emerald-100 text-emerald-900"
          }`}
        >
          {group.origin === "machine" ? "Machine proposal" : "Manual"}
        </span>
        {group.finalized ? (
          <span className="rounded bg-sky-100 px-2 py-0.5 text-xs font-medium text-sky-900">
            Finalized
          </span>
        ) : null}
        <span className="text-xs text-slate-600">
          {group.members.length} answer{group.members.length === 1 ? "" : "s"}
        </span>
        {group.machine_key ? (
          <InlineDisclosure
            summary="Machine comparison key"
            className="text-xs"
          >
            <code className="break-all font-mono">
              key {formatComparisonKey(group.machine_key)}
            </code>
          </InlineDisclosure>
        ) : null}
      </header>

      {canEdit ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <p className="basis-full text-xs text-slate-600">
            Select answers below to split or move them. Shift+click selects a range.
          </p>
          <label className="flex items-center gap-1 text-xs text-slate-600">
            Label
            <input
              type="text"
              value={labelDraft}
              onChange={(e) => onLabelDraft(e.target.value)}
              aria-label={`Label for group ${group.label || group.id}`}
              className="w-40 rounded border border-slate-300 px-2 py-1 text-sm"
            />
          </label>
          <Button
            variant="secondary"
            size="xs"
            type="button"
            disabled={busy}
            onClick={onSaveLabel}
          >
            Save label
          </Button>
          <Button
            variant="secondary"
            size="xs"
            type="button"
            disabled={busy}
            onClick={onToggleFinalize}
          >
            {group.finalized ? "Unfinalize" : "Finalize"}
          </Button>
          {confirmingDelete ? (
            <span className="flex flex-wrap items-center gap-1 text-xs">
              <span className="text-red-700">
                Delete group? {group.members.length} answer
                {group.members.length === 1 ? "" : "s"} move to Other answers; saved scores
                are kept.
              </span>
              <Button variant="secondary" size="sm" className="px-2 border-red-300 text-red-700 hover:bg-red-50"
                disabled={busy}
                onClick={() => {
                  void onDeleteGroup(group).then((ok) => {
                    if (ok) setConfirmingDelete(false);
                  });
                }}
              >
                Confirm delete
              </Button>
              <Button variant="secondary" size="sm" className="px-2"
                onClick={() => setConfirmingDelete(false)}
              >
                Keep group
              </Button>
            </span>
          ) : (
            <Button variant="secondary" size="xs" className="py-1 border-red-300 text-red-700 hover:bg-red-50"
              disabled={busy}
              onClick={() => setConfirmingDelete(true)}
              aria-label={`Delete group ${group.label || group.id}`}
            >
              Delete
            </Button>
          )}
          {group.members.length > 1 ? (
            <span className="flex items-center gap-1 text-xs text-slate-600">
              Split
              <input
                type="text"
                value={splitLabel}
                onChange={(e) => onSplitLabel(e.target.value)}
                placeholder="new group label"
                aria-label={`Split-off group label for group ${group.label || group.id}`}
                className="w-32 rounded border border-slate-300 px-2 py-1"
              />
              <Button
                variant="secondary"
                size="sm"
                disabled={busy || splitSelection.size === 0}
                onClick={onSplit}
              >
                Split {splitSelection.size > 0 ? `${splitSelection.size} selected` : "selected"}{" "}
                into new group
              </Button>
            </span>
          ) : null}
          <BulkMoveSelect
            groups={groups}
            excludeGroupId={group.id}
            includeUngrouped
            disabled={busy || splitSelection.size === 0}
            ariaLabel={`Move selected answers of group ${group.label || group.id} to group`}
            onPick={onMoveSelected}
          />
        </div>
      ) : null}

      <ul className="mt-2 divide-y divide-slate-100">
        {group.members.map((m) => {
          const rec = recognitionByVersion.get(m.submission_version_id);
          return (
            <MemberRow
              key={m.id}
              member={m}
              recognition={rec}
              run={run}
              courseId={courseId}
              aid={aid}
              questionId={questionId}
              canEdit={canEdit}
              ink={ink}
              groups={groups}
              group={group}
              splitChecked={splitSelection.has(m.submission_version_id)}
              onToggleSplit={
                group.members.length > 1
                  ? (shift) => onToggleSplitMember(m.submission_version_id, shift)
                  : undefined
              }
              onMove={onMove}
            />
          );
        })}
      </ul>
    </article>
  );
}

// --- Answer crop ----------------------------------------------------------------

/** Normalized ``[x, y, w, h]`` inside the recognition's ``region`` blob,
 * or null when the stored region cannot frame a page rectangle. */
function answerRegionRect(region: unknown): [number, number, number, number] | null {
  if (typeof region !== "object" || region === null) return null;
  const rect = (region as { rect?: unknown }).rect;
  if (!Array.isArray(rect) || rect.length !== 4) return null;
  if (!rect.every((v) => typeof v === "number" && Number.isFinite(v))) return null;
  const [x, y, w, h] = rect as [number, number, number, number];
  if (x < 0 || y < 0 || w <= 0 || h <= 0 || x + w > 1 || y + h > 1) return null;
  return [x, y, w, h];
}

/**
 * One answer's stored crop. When the recognition pins a packet page and
 * question region, the crop becomes a zoom affordance: clicking opens
 * the full-screen packet PDF on that page with the answer region
 * outlined (rotation stays fixed so the frame stays accurate).
 * ``canZoom`` is false for stale runs — their pinned page/region may
 * no longer match the current packet layout, so the crop stays a
 * plain image rather than opening on the wrong page.
 */
function AnswerCrop({
  courseId,
  aid,
  runId,
  versionId,
  hasCrop,
  page,
  region,
  packetId,
  studentName,
  ink,
  canZoom,
}: {
  courseId: string;
  aid: number;
  runId: number;
  versionId: number;
  hasCrop: boolean;
  page: number | null;
  region: unknown;
  packetId: number | null;
  studentName: string | null;
  ink: InkVariant;
  canZoom: boolean;
}) {
  const [viewerOpen, setViewerOpen] = useState(false);
  const name = studentName ?? "student";
  if (!hasCrop) {
    return (
      <span className="flex h-16 w-24 items-center justify-center rounded border border-dashed border-slate-300 text-xs text-slate-600">
        no crop
      </span>
    );
  }
  // ``page`` is the 0-based packet page index; the dialog wants 1-based.
  const rect = answerRegionRect(region);
  const zoomPage =
    canZoom && packetId !== null && page !== null && rect !== null
      ? page + 1
      : null;
  const img = (
    <img
      src={answerCropUrl(courseId, aid, runId, versionId, ink)}
      alt={
        page !== null
          ? `Answer crop for ${name} on page ${page + 1} of the submission`
          : `Answer crop for ${name}`
      }
      className="h-16 w-24 rounded border border-slate-200 object-contain transition group-hover:border-sky-400 group-hover:shadow-md group-focus-visible:border-sky-400"
      loading="lazy"
    />
  );
  if (zoomPage === null || packetId === null || rect === null) {
    return img;
  }
  return (
    <>
      <button
        type="button"
        onClick={(e) => {
          setViewerOpen(true);
          // Drop focus so the focus-visible zoom overlay doesn't linger
          // after the dialog closes.
          e.currentTarget.blur();
        }}
        aria-label={`View full submission PDF for ${name}`}
        title="View the full submission page"
        className="group relative block cursor-zoom-in rounded focus-visible:outline-2 focus-visible:outline-sky-600"
      >
        {img}
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 flex items-center justify-center rounded bg-slate-900/0 opacity-0 transition group-hover:bg-slate-900/20 group-hover:opacity-100 group-focus-visible:bg-slate-900/20 group-focus-visible:opacity-100"
        >
          <svg
            viewBox="0 0 24 24"
            className="h-6 w-6 text-white drop-shadow"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="m21 21-4.3-4.3" />
            <path d="M11 8v6M8 11h6" />
          </svg>
        </span>
      </button>
      {viewerOpen ? (
        <PdfViewerDialog
          url={examPacketFileUrl(courseId, aid, packetId, ink)}
          initialPage={zoomPage}
          label={`Submission — ${name}`}
          highlight={{ page: zoomPage, rect }}
          allowRotate={false}
          onClose={() => setViewerOpen(false)}
        />
      ) : null}
    </>
  );
}

// --- Answer row -----------------------------------------------------------------

function MemberRow({
  member,
  recognition,
  run,
  courseId,
  aid,
  questionId,
  canEdit,
  ink,
  groups,
  group,
  splitChecked,
  onToggleSplit,
  onMove,
}: {
  member: AnswerGroup["members"][number];
  recognition: AnswerRecognition | undefined;
  run: AnswerGroupRun;
  courseId: string;
  aid: number;
  questionId: number;
  canEdit: boolean;
  ink: InkVariant;
  groups: AnswerGroup[];
  group: AnswerGroup;
  splitChecked: boolean;
  onToggleSplit?: (shiftKey: boolean) => void;
  onMove: (versionId: number, targetGroupId: number | null) => void;
}) {
  const routeKind = useSharedGradingRouteKind();
  return (
    <li className="flex flex-wrap items-start gap-3 py-2">
      {onToggleSplit ? (
        <RangeCheckbox
          checked={splitChecked}
          onToggle={onToggleSplit}
          label={`Select ${member.student_name ?? "answer"}`}
          className="mt-1 h-6 w-6"
        />
      ) : (
        <span className="mt-1 inline-block h-6 w-6" aria-hidden="true" />
      )}
      <AnswerCrop
        courseId={courseId}
        aid={aid}
        runId={run.id}
        versionId={member.submission_version_id}
        hasCrop={recognition?.has_crop ?? false}
        page={recognition?.page ?? null}
        region={recognition?.region}
        packetId={recognition?.packet_id ?? null}
        studentName={member.student_name}
        ink={ink}
        canZoom={!run.stale}
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{member.student_name ?? "Unknown student"}</span>
          <InlineRouterLink
            to={gradingHref(courseId, aid, routeKind, member.submission_version_id, questionId)}
            className="text-xs"
          >
            Open in grading workspace →
          </InlineRouterLink>
          {member.origin === "manual" ? (
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">
              manual
            </span>
          ) : null}
        </div>
        <EvidenceLine recognition={recognition} />
      </div>
      {canEdit ? (
        <MoveSelect
          versionId={member.submission_version_id}
          currentGroupId={group.id}
          groups={groups}
          onMove={onMove}
        />
      ) : null}
    </li>
  );
}

function AnswerRow({
  answer,
  run,
  courseId,
  aid,
  questionId,
  groups,
  canEdit,
  ink,
  selectable = false,
  selected = false,
  selectLabel,
  onToggleSelect,
  onMove,
}: {
  answer: AnswerRecognition;
  run: AnswerGroupRun;
  courseId: string;
  aid: number;
  questionId: number;
  groups: AnswerGroup[];
  canEdit: boolean;
  ink: InkVariant;
  selectable?: boolean;
  selected?: boolean;
  selectLabel?: string;
  onToggleSelect?: (shiftKey: boolean) => void;
  onMove?: (versionId: number, targetGroupId: number | null) => void;
}) {
  const routeKind = useSharedGradingRouteKind();
  const badge = STATUS_BADGES[answer.status];
  return (
    <li className="flex flex-wrap items-start gap-3 py-2">
      {selectable && onToggleSelect ? (
        <RangeCheckbox
          checked={selected}
          onToggle={onToggleSelect}
          label={
            selectLabel ?? `Select ${answer.student_name ?? "answer"} for new group`
          }
          className="mt-1 h-6 w-6"
        />
      ) : (
        <span className="mt-1 inline-block h-6 w-6" aria-hidden="true" />
      )}
      <AnswerCrop
        courseId={courseId}
        aid={aid}
        runId={run.id}
        versionId={answer.submission_version_id}
        hasCrop={answer.has_crop}
        page={answer.page}
        region={answer.region}
        packetId={answer.packet_id}
        studentName={answer.student_name}
        ink={ink}
        canZoom={!run.stale}
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{answer.student_name ?? "Unknown student"}</span>
          <StatusBadge state={badge.text} tone={badge.tone}>
            {badge.text}
          </StatusBadge>
          {answer.detail ? (
            <span className="text-xs text-slate-600">{answer.detail.replaceAll("_", " ")}</span>
          ) : null}
          <InlineRouterLink
            to={gradingHref(courseId, aid, routeKind, answer.submission_version_id, questionId)}
            className="text-xs"
          >
            Open in grading workspace →
          </InlineRouterLink>
        </div>
        <EvidenceLine recognition={answer} />
      </div>
      {canEdit && onMove ? (
        <MoveSelect
          versionId={answer.submission_version_id}
          currentGroupId={answer.group_id}
          groups={groups}
          onMove={onMove}
        />
      ) : null}
    </li>
  );
}

/** Display form for a comparison key: ``math:`` values are exact
 * num/den rationals, so integers (``math:2/1``) render as ``math:2``. */
function formatComparisonKey(key: string): string {
  const m = /^math:(-?\d+)\/1$/.exec(key);
  return m ? `math:${m[1]}` : key;
}

function EvidenceLine({ recognition }: { recognition: AnswerRecognition | undefined }) {
  if (!recognition) {
    return <p className="mt-1 text-xs text-slate-600">No recognition record.</p>;
  }
  const bits: string[] = [];
  if (recognition.normalized_text) bits.push(`“${recognition.normalized_text}”`);
  else if (recognition.raw_text) bits.push(`raw “${recognition.raw_text}”`);
  if (recognition.comparison_key) bits.push(`key ${formatComparisonKey(recognition.comparison_key)}`);
  if (recognition.confidence !== null && recognition.confidence !== undefined) {
    bits.push(`confidence ${Math.round(recognition.confidence * 100)}%`);
  }
  return (
    <p className="mt-1 text-xs text-slate-600">
      {bits.length > 0 ? `Best-effort OCR: ${bits.join(" · ")}` : "No recognized text."}
      {recognition.status === "unreadable" || recognition.status === "failed"
        ? " — review the crop image directly."
        : ""}
    </p>
  );
}

/** Action dropdown for bulk moves: picking a target fires ``onPick``
 * once and the control returns to its placeholder (it holds no state). */
function BulkMoveSelect({
  groups,
  excludeGroupId,
  includeUngrouped,
  disabled,
  ariaLabel,
  onPick,
}: {
  groups: AnswerGroup[];
  excludeGroupId?: number;
  includeUngrouped: boolean;
  disabled: boolean;
  ariaLabel: string;
  onPick: (targetGroupId: number | null) => void;
}) {
  return (
    <label
      className={`flex items-center gap-1 text-xs text-slate-600 ${
        disabled ? "opacity-50" : ""
      }`}
    >
      Move selected to
      <select
        className="cursor-pointer rounded border border-slate-300 bg-white px-1 py-1 text-xs disabled:cursor-not-allowed"
        value=""
        disabled={disabled}
        onChange={(e) => {
          const v = e.target.value;
          if (v === "") return;
          onPick(v === "ungrouped" ? null : Number(v));
        }}
        aria-label={ariaLabel}
      >
        <option value="" disabled>
          choose…
        </option>
        {includeUngrouped ? <option value="ungrouped">— Ungrouped —</option> : null}
        {groups
          .filter((g) => g.id !== excludeGroupId)
          .map((g) => (
            <option key={g.id} value={g.id}>
              {g.label || `Group ${g.id}`}
              {g.origin === "machine" ? " (proposal)" : ""}
            </option>
          ))}
      </select>
    </label>
  );
}

/** Checkbox that reports the Shift modifier on click so callers can
 * apply shift+click range toggling (see lib/rangeSelection). The toggle
 * runs in onClick — the only handler that carries `shiftKey` — while
 * onChange stays a controlled-input no-op. */
function RangeCheckbox({
  checked,
  onToggle,
  label,
  className,
}: {
  checked: boolean;
  onToggle: (shiftKey: boolean) => void;
  label: string;
  className: string;
}) {
  return (
    <input
      type="checkbox"
      checked={checked}
      onChange={() => undefined}
      onClick={(e) => onToggle(e.shiftKey)}
      aria-label={label}
      title="Shift+click selects a range"
      className={className}
    />
  );
}

function MoveSelect({
  versionId,
  currentGroupId,
  groups,
  onMove,
}: {
  versionId: number;
  currentGroupId: number | null;
  groups: AnswerGroup[];
  onMove: (versionId: number, targetGroupId: number | null) => void;
}) {
  return (
    <label className="flex items-center gap-1 text-xs text-slate-600">
      Move to
      <select
        className="rounded border border-slate-300 px-1 py-1 text-xs"
        value={currentGroupId ?? ""}
        onChange={(e) => {
          const v = e.target.value;
          onMove(versionId, v === "" ? null : Number(v));
        }}
        aria-label={`Move answer ${versionId} to group`}
      >
        <option value="">— Ungrouped —</option>
        {groups.map((g) => (
          <option key={g.id} value={g.id} disabled={g.id === currentGroupId}>
            {g.label || `Group ${g.id}`}
            {g.origin === "machine" ? " (proposal)" : ""}
          </option>
        ))}
      </select>
    </label>
  );
}
