import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  createLearnerQuizRegradeRequest,
  deleteLearnerQuizResponseFile,
  getLearnerQuiz,
  getLearnerQuizAttempt,
  saveLearnerQuizResponse,
  startLearnerQuizAttempt,
  submitLearnerQuizAttempt,
  uploadLearnerQuizResponseFile,
  type LearnerQuizDetail,
  type LearnerQuizQuestionNode,
  type LearnerQuizAttemptView,
  type LearnerQuizGrade,
  type LearnerQuizRegradeSummary,
} from "../api/client";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import { QuizLearnerAutoGradedResponse } from "../components/QuizAutoGradedResponse";
import { QuizCorrectAnswer } from "../components/QuizCorrectAnswer";
import { QuizSectionNav } from "../components/QuizSectionNav";
import { HelpLink } from "../components/HelpLink";
import {
  initialAnswerDraft,
  payloadFromDraft,
  QuizQuestionAnswer,
  type QuizAnswerDraft,
  type QuizAnswerSaveStatus,
} from "../components/QuizQuestionAnswer";
import {
  RegradeDisputeForm,
  RegradeRequestStatus,
  useRegradeDisputeFocus,
} from "../components/RegradeRequestStatus";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { InstructorComment } from "../components/feedback";
import { quizSubmissionAvailability } from "../lib/submissionAvailability";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { buildQuizSections, type QuizSection } from "../lib/quizSections";
import { usePageTitle } from "../lib/usePageTitle";
import { formatPoints, formatScoreOutOf } from "../lib/points";
import { Button } from "../components/Button";
import { useObserverContext } from "../lib/observer";

const AUTOSAVE_DELAY_MS = 800;

/** Countdown milestones announced politely as they are crossed. */
const TIME_MILESTONES: ReadonlyArray<readonly [number, string]> = [
  [10 * 60_000, "10 minutes"],
  [5 * 60_000, "5 minutes"],
  [60_000, "1 minute"],
];

/** Leaf types the backend auto-scores (mirrors grading._AUTO_TYPES). */
const AUTO_GRADED_TYPES = new Set([
  "short_answer",
  "numeric",
  "true_false",
  "multiple_choice",
  "ordering",
  "matching",
]);

type SaveStatus = QuizAnswerSaveStatus;
type Draft = QuizAnswerDraft;

/** Merge two attempt snapshots, keeping the higher revision per response. */
function mergeAttempts(
  prev: LearnerQuizAttemptView,
  next: LearnerQuizAttemptView,
): LearnerQuizAttemptView {
  const responses = { ...prev.responses };
  for (const [qid, r] of Object.entries(next.responses)) {
    const existing = responses[qid];
    if (!existing || r.revision >= existing.revision) {
      responses[qid] = r;
    }
  }
  return { ...next, responses };
}

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : fallback;
}

/** Upload failures arrive as field_errors; surface the file message. */
function fileErrorDetail(e: unknown): string {
  if (e instanceof ApiError) {
    const msgs = e.fieldErrors?.file;
    if (Array.isArray(msgs) && msgs.length > 0) {
      return msgs.map(String).join(" ");
    }
    return e.message;
  }
  return errorDetail(e, "Upload failed — try again.");
}

function fmtDateTime(value: string | null, timeZone: string | null): string {
  if (!value) return "";
  return formatDateTimeInTimeZone(value, timeZone) || value;
}

/** Countdown display for the quiz time limit (mm:ss, or h:mm:ss). */
function formatRemaining(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = h > 0 ? String(m).padStart(2, "0") : String(m);
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function ReleasedGrade({
  grade,
  autoGraded,
}: {
  grade: LearnerQuizGrade | undefined;
  autoGraded: boolean;
}) {
  if (!grade) {
    return <p className="mt-1 text-xs text-slate-600">Not yet graded.</p>;
  }
  if (grade.state === "excluded") {
    return (
      <p className="mt-1 text-xs text-slate-600">
        This question was excluded from grading.
      </p>
    );
  }
  if (grade.state !== "graded" || grade.points === null) {
    return <p className="mt-1 text-xs text-slate-600">Not yet graded.</p>;
  }
  return (
    <div className="mt-1 space-y-2">
      <p className="text-sm">
        <span className="font-semibold text-slate-900">{grade.points}</span>
        {" / "}
        {formatPoints(grade.max_points)}
        {autoGraded ? (
          <>
            {" "}
            <HelpLink slug="quiz-auto-grading" />
          </>
        ) : null}
      </p>
      {grade.comment ? <InstructorComment comment={grade.comment} /> : null}
    </div>
  );
}

/** Released grade plus the learner's regrade-request status/dispute UI. */
function ReleasedQuestionGrade({
  courseId,
  quizId,
  questionId,
  title,
  autoGraded,
  grade,
  summaries,
  requestsEnabled,
  onFiled,
  timeZone,
}: {
  courseId: string;
  quizId: number;
  questionId: number;
  title: string;
  autoGraded: boolean;
  grade: LearnerQuizGrade | undefined;
  summaries: LearnerQuizRegradeSummary[] | undefined;
  requestsEnabled: boolean;
  onFiled: (questionId: number, summary: LearnerQuizRegradeSummary) => void;
  timeZone: string | null;
}) {
  const observer = useObserverContext();
  // A dispute needs a decided grade to contest (graded or excluded) and
  // an open request window; the status component offers re-dispute
  // whenever the latest request is resolved (ADR 0085).
  const canDispute =
    !observer && grade !== undefined && grade.state !== "ungraded" && requestsEnabled;
  const [disputing, setDisputing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [disputeError, setDisputeError] = useState<unknown>(null);
  const { refs: disputeFocusRefs, onClosed: disputeClosed } =
    useRegradeDisputeFocus(disputing);

  async function submitDispute(reason: string) {
    setBusy(true);
    setDisputeError(null);
    try {
      const created = await createLearnerQuizRegradeRequest(courseId, quizId, {
        question_id: questionId,
        reason,
      });
      disputeClosed();
      onFiled(questionId, created);
      setDisputing(false);
    } catch (e) {
      setDisputeError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <ReleasedGrade grade={grade} autoGraded={autoGraded} />
      {disputing ? (
        <RegradeDisputeForm
          itemLabel={title}
          busy={busy}
          error={disputeError}
          onSubmit={(reason) => void submitDispute(reason)}
          onCancel={() => {
            disputeClosed();
            setDisputing(false);
            setDisputeError(null);
          }}
        />
      ) : (
        <RegradeRequestStatus
          summaries={summaries}
          canDispute={canDispute}
          onDispute={() => setDisputing(true)}
          timeZone={timeZone}
          focusRefs={disputeFocusRefs}
          currentScore={
            grade?.state === "excluded"
              ? "Excluded from grading"
              : grade?.points !== null && grade?.points !== undefined
                ? formatScoreOutOf(grade.points, grade.max_points)
                : null
          }
        />
      )}
    </div>
  );
}

function answerIsComplete(
  node: LearnerQuizQuestionNode,
  draft: Draft | undefined,
  hasSavedResponse: boolean,
  touched: boolean,
): boolean {
  if (!draft || (!hasSavedResponse && !touched)) return false;
  const payload = payloadFromDraft(node, draft);
  if (payload === null) return false;
  if (
    (node.question_type === "short_answer" || node.question_type === "essay") &&
    typeof payload.text === "string" &&
    payload.text.trim() === ""
  ) {
    return false;
  }
  return true;
}

function draftAnswerSummary(node: LearnerQuizQuestionNode, draft: Draft): string {
  const payload = payloadFromDraft(node, draft);
  if (payload !== null) return answerSummary(node, payload);
  if (node.question_type === "matching") {
    const matches = (draft as { matches: Record<string, string> }).matches;
    const lines = node.match_lefts.map((left) => {
      const value = matches[String(left.id)];
      return `${left.text}: ${value || "No match"}`;
    });
    return lines.length ? lines.join("; ") : "No matches selected";
  }
  return answerSummary(node, payload);
}

function savedConflictAnswerSummary(
  node: LearnerQuizQuestionNode,
  attempt: LearnerQuizAttemptView | null,
): string {
  const saved = attempt?.responses[String(node.id)];
  return saved ? answerSummary(node, saved.payload) : "No saved answer exists.";
}

function answerSummary(
  node: LearnerQuizQuestionNode,
  payload: Record<string, unknown> | null,
): string {
  if (payload === null) return "No complete answer entered.";
  switch (node.question_type) {
    case "short_answer":
    case "essay":
      return typeof payload.text === "string" && payload.text.trim()
        ? payload.text
        : "Blank answer";
    case "numeric":
      return typeof payload.value === "string" && payload.value
        ? payload.value
        : "Blank answer";
    case "true_false":
      return typeof payload.answer === "boolean"
        ? payload.answer ? "True" : "False"
        : "No answer selected";
    case "multiple_choice":
    case "ordering": {
      const ids = Array.isArray(payload.option_ids)
        ? payload.option_ids.filter((id): id is string => typeof id === "string")
        : [];
      const labels = ids.map(
        (id) => node.options.find((option) => option.id === id)?.text ?? "Unknown option",
      );
      return labels.length ? labels.join(", ") : "No answer selected";
    }
    case "matching": {
      const matches =
        payload.matches && typeof payload.matches === "object"
          ? (payload.matches as Record<string, unknown>)
          : {};
      const lines = Object.entries(matches).map(([id, value]) => {
        const left = node.match_lefts.find((item) => String(item.id) === id)?.text ?? id;
        return `${left}: ${typeof value === "string" ? value : "No match"}`;
      });
      return lines.length ? lines.join("; ") : "No matches selected";
    }
    default:
      return "Answer details unavailable.";
  }
}

interface ConflictRecovery {
  loading: boolean;
  serverAttempt: LearnerQuizAttemptView | null;
  error: string | null;
}

/** Initial CAS baselines for drafts loaded from one attempt snapshot. */
function initialResponseBaseRevisions(
  questions: LearnerQuizQuestionNode[],
  attempt: LearnerQuizAttemptView | null,
): Record<number, number> {
  const revisions: Record<number, number> = {};
  for (const node of questions) {
    if (node.kind !== "leaf") continue;
    revisions[node.id] = attempt?.responses[String(node.id)]?.revision ?? 0;
  }
  return revisions;
}

// --- page --------------------------------------------------------------------

export function LearnerQuizPage() {
  const { courseId, quizId } = useParams<{ courseId: string; quizId: string }>();
  const qid = Number(quizId);
  const cid = courseId ?? "";
  const observer = useObserverContext();

  const [detail, setDetail] = useState<LearnerQuizDetail | null>(null);
  usePageTitle(detail ? `${detail.title} — Quiz` : "Quiz");
  const [attempt, setAttempt] = useState<LearnerQuizAttemptView | null>(null);
  const [attemptLoaded, setAttemptLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [statuses, setStatuses] = useState<Record<number, SaveStatus>>({});
  const [fileBusy, setFileBusy] = useState<Record<number, boolean>>({});
  const [fileStatuses, setFileStatuses] = useState<Record<number, SaveStatus>>({});
  const [fileErrors, setFileErrors] = useState<Record<number, string>>({});
  const [conflicts, setConflicts] = useState<Record<number, ConflictRecovery>>({});
  const [confirmSubmit, setConfirmSubmit] = useState(false);
  const [submitBusy, setSubmitBusy] = useState(false);
  const [sectionIndex, setSectionIndex] = useState(0);
  const timers = useRef<Record<number, ReturnType<typeof setTimeout>>>({});
  // Latest attempt/drafts for debounced saves — timers capture stable
  // callbacks, so they must read current state through a ref.
  const latest = useRef<{ attempt: LearnerQuizAttemptView | null; drafts: Record<number, Draft> }>({
    attempt: null,
    drafts: {},
  });
  // Per-question in-flight save chains — debounced timers for different
  // questions overlap, and each PUT returns a whole-attempt snapshot, so
  // saves are serialized per question and snapshots merged by revision.
  const inFlight = useRef<Record<number, Promise<unknown>>>({});
  const fileInFlight = useRef<Record<number, Promise<boolean>>>({});
  // Latest settled save outcome per question. In-flight entries are removed
  // when they settle so an old conflict cannot block a deadline submit
  // forever; manual submission still consults these outcomes before it is
  // allowed to freeze the attempt.
  const saveOutcomes = useRef<Record<number, boolean>>({});
  const editGeneration = useRef<Record<number, number>>({});
  const conflictRequest = useRef<Record<number, number>>({});
  // Revision the current draft is based on. Background attempt refreshes
  // intentionally do not advance this baseline: doing so would make a
  // subsequent autosave overwrite another tab's newer answer without the
  // CAS conflict the learner must resolve explicitly.
  const responseBaseRevisions = useRef<Record<number, number>>({});
  // Mirror conflict presence synchronously for edit handlers; React state
  // catches up in the same commit but autosave decisions must not depend on
  // a render having happened first.
  const conflictsRef = useRef<Record<number, ConflictRecovery>>({});
  const submitLock = useRef(false);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) {
      setError("Invalid quiz link.");
      setAttemptLoaded(true);
      return;
    }
    try {
      const [quiz, att] = await Promise.all([
        getLearnerQuiz(courseId, qid),
        getLearnerQuizAttempt(courseId, qid),
      ]);
      setDetail(quiz);
      setSectionIndex(0);
      const a = att.attempt;
      setAttempt(a);
      setAttemptLoaded(true);
      latest.current = { attempt: a, drafts: {} };
      const nextDrafts: Record<number, Draft> = {};
      for (const node of quiz.questions) {
        if (node.kind !== "leaf") continue;
        nextDrafts[node.id] = initialAnswerDraft(node, a?.responses[String(node.id)]);
      }
      setDrafts(nextDrafts);
      latest.current.drafts = nextDrafts;
      responseBaseRevisions.current = initialResponseBaseRevisions(quiz.questions, a);
      saveOutcomes.current = {};
      editGeneration.current = {};
      conflictsRef.current = {};
      setConflicts({});
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load quiz."));
    }
  }, [courseId, qid]);

  useEffect(() => {
    const pending = timers.current;
    void Promise.resolve().then(load);
    return () => {
      for (const t of Object.values(pending)) clearTimeout(t);
    };
  }, [load]);

  useEffect(() => {
    latest.current = { attempt, drafts };
  }, [attempt, drafts]);

  // Group pagination (quiz.paginate_by_group): one page per top-level
  // outline group plus one page per contiguous run of ungrouped
  // questions. Off → the whole outline renders on a single page.
  const sections = useMemo(
    () =>
      detail?.paginate_by_group === true
        ? buildQuizSections(detail.questions ?? [])
        : [],
    [detail],
  );
  const paginated = sections.length > 0;
  const safeSectionIndex =
    sections.length > 0 ? Math.min(sectionIndex, sections.length - 1) : 0;
  const section = paginated ? sections[safeSectionIndex] : null;
  const contentRef = useRef<HTMLDivElement | null>(null);
  const sectionHeadingRef = useRef<HTMLHeadingElement | null>(null);
  const focusSectionHeading = useRef(false);
  const prevSectionIndex = useRef<number | null>(null);
  useEffect(() => {
    if (
      prevSectionIndex.current !== null &&
      prevSectionIndex.current !== safeSectionIndex
    ) {
      contentRef.current?.scrollIntoView?.({ block: "start" });
      if (focusSectionHeading.current) {
        focusSectionHeading.current = false;
        sectionHeadingRef.current?.focus();
      }
    }
    prevSectionIndex.current = safeSectionIndex;
  }, [safeSectionIndex]);

  const goToSection = useCallback(
    (index: number, via: "step" | "jump") => {
      if (via === "jump") {
        if (index === sectionIndex) {
          // Same page: no state change means no effect run, so move
          // focus directly rather than queuing a stale focus request
          // that a later step navigation would wrongly consume.
          sectionHeadingRef.current?.focus();
        } else {
          focusSectionHeading.current = true;
        }
      }
      setSectionIndex(index);
    },
    [sectionIndex],
  );

  const setStatus = useCallback((qidKey: number, s: SaveStatus) => {
    setStatuses((prev) => ({ ...prev, [qidKey]: s }));
  }, []);

  const writeConflicts = useCallback(
    (
      updater: (prev: Record<number, ConflictRecovery>) => Record<number, ConflictRecovery>,
    ) => {
      // Keep the ref authoritative so autosave/edit decisions are
      // synchronous; state is the same value for rendering.
      const next = updater(conflictsRef.current);
      conflictsRef.current = next;
      setConflicts(next);
    },
    [],
  );

  const refreshConflict = useCallback(
    async (questionId: number) => {
      const requestId = (conflictRequest.current[questionId] ?? 0) + 1;
      conflictRequest.current[questionId] = requestId;
      writeConflicts((prev) => ({
        ...prev,
        [questionId]: { loading: true, serverAttempt: null, error: null },
      }));
      try {
        const document = await getLearnerQuizAttempt(cid, qid);
        if (conflictRequest.current[questionId] !== requestId) return;
        if (!document.attempt) {
          throw new Error("The latest saved answer is unavailable because this attempt no longer exists.");
        }
        const merged = latest.current.attempt
          ? mergeAttempts(latest.current.attempt, document.attempt)
          : document.attempt;
        setAttempt(merged);
        latest.current.attempt = merged;
        writeConflicts((prev) => ({
          ...prev,
          [questionId]: {
            loading: false,
            serverAttempt: document.attempt,
            error: null,
          },
        }));
      } catch (e) {
        if (conflictRequest.current[questionId] !== requestId) return;
        writeConflicts((prev) => ({
          ...prev,
          [questionId]: {
            loading: false,
            serverAttempt: null,
            error: errorDetail(e, "Could not fetch the latest saved answer."),
          },
        }));
      }
    },
    [cid, qid, writeConflicts],
  );

  const doSave = useCallback(
    async (node: LearnerQuizQuestionNode) => {
      const { attempt: att, drafts: currentDrafts } = latest.current;
      if (!att || !att.writable) return false;
      const draft = currentDrafts[node.id];
      if (!draft) return false;
      const payload = payloadFromDraft(node, draft);
      const generation = editGeneration.current[node.id] ?? 0;
      const saved = att.responses[String(node.id)];
      if (payload === null) {
        // Incomplete drafts cannot be cleared server-side — keep the
        // last saved answer and say so instead of silently diverging.
        setStatus(node.id, saved ? "incomplete" : "idle");
        return true;
      }
      // Skip no-op saves (payload identical to last saved).
      if (saved && JSON.stringify(saved.payload) === JSON.stringify(payload)) {
        // Identical content can be merged without a conflict; adopting its
        // newer revision does not discard either version.
        responseBaseRevisions.current[node.id] = saved.revision;
        setStatus(node.id, "saved");
        return true;
      }
      setStatus(node.id, "saving");
      try {
        // Always CAS — including revision 0 for a locally unseen first
        // response. Omitting the field would let two tabs' first answers
        // overwrite each other silently.
        const expectedRevision =
          responseBaseRevisions.current[node.id] ?? saved?.revision ?? 0;
        const res = await saveLearnerQuizResponse(
          cid,
          qid,
          node.id,
          payload,
          expectedRevision,
        );
        if (res.attempt) {
          responseBaseRevisions.current[node.id] =
            res.attempt.responses[String(node.id)]?.revision ?? expectedRevision;
          const merged = latest.current.attempt
            ? mergeAttempts(latest.current.attempt, res.attempt)
            : res.attempt;
          setAttempt(merged);
          latest.current.attempt = merged;
        }
        if ((editGeneration.current[node.id] ?? 0) === generation) {
          setStatus(node.id, "saved");
        }
        return true;
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          setStatus(node.id, "conflict");
          void refreshConflict(node.id);
        } else {
          setStatus(node.id, "error");
        }
        return false;
      }
    },
    [cid, qid, refreshConflict, setStatus],
  );

  // Serialize saves per question: each PUT returns a whole-attempt
  // snapshot, so overlapping saves for the same question could send a
  // stale CAS revision.
  const saveNow = useCallback(
    (node: LearnerQuizQuestionNode): Promise<boolean> => {
      const job = (inFlight.current[node.id] ?? Promise.resolve()).then(() =>
        doSave(node),
      );
      inFlight.current[node.id] = job;
      void job.then(
        (outcome) => {
          saveOutcomes.current[node.id] = outcome;
          if (inFlight.current[node.id] === job) {
            delete inFlight.current[node.id];
          }
        },
        () => {
          saveOutcomes.current[node.id] = false;
          if (inFlight.current[node.id] === job) {
            delete inFlight.current[node.id];
          }
        },
      );
      return job;
    },
    [doSave],
  );

  const onDraft = useCallback(
    (node: LearnerQuizQuestionNode, draft: Draft) => {
      setDrafts((prev) => ({ ...prev, [node.id]: draft }));
      latest.current.drafts = { ...latest.current.drafts, [node.id]: draft };
      if (node.question_type === "file_upload") {
        return;
      }
      // Edits made while a conflict panel is open are still local work:
      // count them for progress/generation even though autosave stays paused
      // until the learner explicitly resolves the conflict.
      editGeneration.current[node.id] = (editGeneration.current[node.id] ?? 0) + 1;
      if (
        submitLock.current ||
        !latest.current.attempt?.writable ||
        conflictsRef.current[node.id] !== undefined
      ) {
        return;
      }
      setStatus(node.id, "not_saved");
      const existing = timers.current[node.id];
      if (existing) clearTimeout(existing);
      timers.current[node.id] = setTimeout(() => {
        void saveNow(node);
      }, AUTOSAVE_DELAY_MS);
    },
    [saveNow, setStatus],
  );

  const updateConflictAttempt = useCallback(
    (node: LearnerQuizQuestionNode, serverAttempt: LearnerQuizAttemptView) => {
      const current = latest.current.attempt;
      const merged = current ? mergeAttempts(current, serverAttempt) : serverAttempt;
      const responses = { ...merged.responses };
      const serverResponse = serverAttempt.responses[String(node.id)];
      if (serverResponse) responses[String(node.id)] = serverResponse;
      else delete responses[String(node.id)];
      const updated = { ...merged, responses };
      latest.current.attempt = updated;
      setAttempt(updated);
      return serverResponse;
    },
    [],
  );

  const adoptSavedConflictAnswer = useCallback(
    (node: LearnerQuizQuestionNode): boolean => {
      const recovery = conflicts[node.id];
      if (!recovery?.serverAttempt) return false;
      const shownRevision =
        recovery.serverAttempt.responses[String(node.id)]?.revision ?? -1;
      const currentRevision =
        latest.current.attempt?.responses[String(node.id)]?.revision ?? -1;
      if (currentRevision > shownRevision) {
        // A poll observed an even newer saved answer after this panel was
        // populated. Refresh the comparison instead of resolving against a
        // stale version.
        void refreshConflict(node.id);
        return false;
      }
      const saved = updateConflictAttempt(node, recovery.serverAttempt);
      responseBaseRevisions.current[node.id] = saved?.revision ?? 0;
      const draft = initialAnswerDraft(node, saved);
      setDrafts((prev) => ({ ...prev, [node.id]: draft }));
      latest.current.drafts = { ...latest.current.drafts, [node.id]: draft };
      const timer = timers.current[node.id];
      if (timer) clearTimeout(timer);
      delete timers.current[node.id];
      editGeneration.current[node.id] = (editGeneration.current[node.id] ?? 0) + 1;
      saveOutcomes.current[node.id] = true;
      setStatus(node.id, saved ? "saved" : "idle");
      writeConflicts((prev) => {
        const next = { ...prev };
        delete next[node.id];
        return next;
      });
      return true;
    },
    [conflicts, refreshConflict, setStatus, updateConflictAttempt, writeConflicts],
  );

  const replaceConflictWithLocalAnswer = useCallback(
    (node: LearnerQuizQuestionNode): boolean => {
      const recovery = conflicts[node.id];
      if (!recovery?.serverAttempt) return false;
      const shownRevision =
        recovery.serverAttempt.responses[String(node.id)]?.revision ?? -1;
      const currentRevision =
        latest.current.attempt?.responses[String(node.id)]?.revision ?? -1;
      if (currentRevision > shownRevision) {
        // Never base the explicit replacement CAS on a stale conflict fetch.
        void refreshConflict(node.id);
        return false;
      }
      const saved = updateConflictAttempt(node, recovery.serverAttempt);
      // Revision 0 is intentional when the GET found no response: it makes
      // a concurrent first save conflict instead of being overwritten.
      responseBaseRevisions.current[node.id] = saved?.revision ?? 0;
      writeConflicts((prev) => {
        const next = { ...prev };
        delete next[node.id];
        return next;
      });
      setStatus(node.id, "not_saved");
      void saveNow(node);
      return true;
    },
    [conflicts, refreshConflict, saveNow, setStatus, updateConflictAttempt, writeConflicts],
  );

  const onFile = useCallback(
    (node: LearnerQuizQuestionNode, file: File | null): Promise<boolean> => {
      if (submitLock.current) return Promise.resolve(false);
      setFileBusy((p) => ({ ...p, [node.id]: true }));
      setFileStatuses((p) => ({ ...p, [node.id]: "saving" }));
      const job = (async () => {
        try {
          if (file) {
            await uploadLearnerQuizResponseFile(cid, qid, node.id, file);
          } else {
            await deleteLearnerQuizResponseFile(cid, qid, node.id);
          }
          const att = await getLearnerQuizAttempt(cid, qid);
          if (att.attempt) {
            const merged = latest.current.attempt
              ? mergeAttempts(latest.current.attempt, att.attempt)
              : att.attempt;
            setAttempt(merged);
            latest.current.attempt = merged;
          }
          setFileStatuses((p) => ({ ...p, [node.id]: "saved" }));
          setFileErrors((p) => {
            const next = { ...p };
            delete next[node.id];
            return next;
          });
          return true;
        } catch (e) {
          setFileStatuses((p) => ({ ...p, [node.id]: "error" }));
          setFileErrors((p) => ({
            ...p,
            [node.id]: fileErrorDetail(e),
          }));
          return false;
        } finally {
          setFileBusy((p) => ({ ...p, [node.id]: false }));
        }
      })();
      fileInFlight.current[node.id] = job;
      void job.then(() => {
        if (fileInFlight.current[node.id] === job) {
          delete fileInFlight.current[node.id];
        }
      });
      return job;
    },
    [cid, qid],
  );

  const startInitiatedRef = useRef(false);
  // Monotonic counter bumped when a manual start begins — in-flight
  // resync responses issued before it are discarded (see the resync
  // effect), so a slow poll can never overwrite the start's own state.
  const startCounterRef = useRef(0);
  // True from the moment a manual start begins until its POST settles —
  // polls issued in that window captured the already-bumped counter, so
  // the counter alone cannot discard them.
  const startInFlightRef = useRef(false);
  // Set when the null-attempt resync discovers a server-side attempt —
  // the transition effect below owns focus/announcement for it.
  const attemptDiscoveredRef = useRef(false);
  const onStart = useCallback(async () => {
    startCounterRef.current += 1;
    startInFlightRef.current = true;
    try {
      const res = await startLearnerQuizAttempt(cid, qid);
      if (res.attempt) {
        startInitiatedRef.current = true;
        setAttempt(res.attempt);
        const savedDrafts: Record<number, Draft> = {};
        for (const node of detail?.questions ?? []) {
          if (node.kind !== "leaf") continue;
          savedDrafts[node.id] = initialAnswerDraft(node, res.attempt.responses[String(node.id)]);
        }
        setDrafts((prev) => ({ ...prev, ...savedDrafts }));
        latest.current.attempt = res.attempt;
        latest.current.drafts = { ...latest.current.drafts, ...savedDrafts };
        responseBaseRevisions.current = initialResponseBaseRevisions(
          detail?.questions ?? [],
          res.attempt,
        );
        saveOutcomes.current = {};
        editGeneration.current = {};
        setError(null);
      }
    } catch (e) {
      setError(errorDetail(e, "Could not start the quiz."));
    } finally {
      startInFlightRef.current = false;
    }
  }, [cid, detail, qid]);

  const onRegradeFiled = useCallback(
    (questionId: number, summary: LearnerQuizRegradeSummary) => {
      setAttempt((prev) =>
        prev
          ? {
              ...prev,
              regrade_requests: {
                ...(prev.regrade_requests ?? {}),
                [String(questionId)]: [
                  ...(prev.regrade_requests?.[String(questionId)] ?? []),
                  summary,
                ],
              },
            }
          : prev,
      );
    },
    [],
  );

  // Flush pending autosaves AND in-flight saves so the last edits are
  // captured before the attempt freezes. Shared by the manual submit
  // button and the time-limit auto-submit.
  const performSubmit = useCallback(async (requireCleanSaves = false) => {
    if (submitLock.current) return;
    submitLock.current = true;
    setSubmitBusy(true);
    try {
      const fileJobs = Object.values(fileInFlight.current);
      const flushResults: unknown[] = [];
      for (const [key, t] of Object.entries(timers.current)) {
        clearTimeout(t);
        delete timers.current[Number(key)];
        const node = detail?.questions.find((n) => n.id === Number(key));
        if (node) flushResults.push(await saveNow(node));
      }
      flushResults.push(...(await Promise.allSettled(Object.values(inFlight.current))).map((r) =>
        r.status === "fulfilled" ? r.value : false,
      ));
      flushResults.push(...(await Promise.all(fileJobs)));
      if (requireCleanSaves) {
        if (Object.keys(conflictsRef.current).length > 0) {
          throw new Error(
            "Resolve each answer that changed elsewhere before submitting; the quiz was not submitted.",
          );
        }
        const settledSaveFailed =
          Object.values(saveOutcomes.current).some((outcome) => outcome === false);
        if (flushResults.some((r) => r === false) || settledSaveFailed) {
          throw new Error("Some answers or files could not be saved; the quiz was not submitted.");
        }
      }
      const res = await submitLearnerQuizAttempt(cid, qid);
      if (res.attempt) {
        setAttempt(res.attempt);
        latest.current.attempt = res.attempt;
      }
      return true;
    } finally {
      submitLock.current = false;
      setSubmitBusy(false);
    }
  }, [cid, detail, qid, saveNow]);

  const manualSubmitRef = useRef(false);
  const onSubmit = useCallback(async () => {
    try {
      manualSubmitRef.current = true;
      const submitted = await performSubmit(true);
      if (!submitted) {
        // The lock was already held (auto-submit in flight) — the expiry
        // path owns attribution, not this click.
        manualSubmitRef.current = false;
      }
      setConfirmSubmit(false);
      setError(null);
    } catch (e) {
      manualSubmitRef.current = false;
      setError(errorDetail(e, "Could not submit the quiz."));
    }
  }, [performSubmit]);

  // Optional quiz time limit: the server reports the auto-submit
  // instant (`auto_submit_at`, already clamped to the due date); the
  // countdown ticks once a second and fires the same submit path when
  // it reaches zero — including when the learner navigates away, where
  // the server-side sweep performs the close instead.
  const parsedDeadline =
    attempt !== null &&
    attempt.state === "in_progress" &&
    attempt.auto_submit_at
      ? Date.parse(attempt.auto_submit_at)
      : NaN;
  const autoSubmitAt = Number.isFinite(parsedDeadline) ? parsedDeadline : null;
  const [nowMs, setNowMs] = useState(() => Date.now());
  const autoSubmitFiredFor = useRef<number | null>(null);
  const autoSubmitRetryAt = useRef(0);

  // A11Y-11: polite live-region announcements for timer milestones,
  // staff-granted extra time, and automatic submission. The visual
  // countdown itself is not continuously announced (role="timer" has
  // implicit aria-live="off"); these are the deliberate, sparse notices.
  const [timeNotice, setTimeNotice] = useState<{ n: number; text: string } | null>(null);
  const announceTime = useCallback((text: string) => {
    setTimeNotice((prev) => ({ n: (prev?.n ?? 0) + 1, text }));
  }, []);
  const prevDeadlineRef = useRef<number | null>(null);
  const announcedMilestonesRef = useRef<Set<number>>(new Set());
  const prevRemainingRef = useRef<number | null>(null);
  const statusRef = useRef<HTMLParagraphElement | null>(null);
  const prevAttemptStateRef = useRef<string | null>(null);
  // Latches true once the countdown reaches zero so the submission
  // transition can be attributed to expiry even after the attempt
  // document no longer carries the deadline.
  const expiredRef = useRef(false);

  // Best-effort resync of the attempt document — picks up server-side
  // changes like staff-granted extra time or a close from another tab.
  const refreshAttempt = useCallback(async () => {
    try {
      const doc = await getLearnerQuizAttempt(cid, qid);
      if (doc.attempt) {
        const merged = latest.current.attempt
          ? mergeAttempts(latest.current.attempt, doc.attempt)
          : doc.attempt;
        setAttempt(merged);
        latest.current.attempt = merged;
      }
    } catch {
      // Polling/resync is best-effort; the next tick retries.
    }
  }, [cid, qid]);

  const fireAutoSubmit = useCallback(() => {
    if (autoSubmitAt === null) return;
    const now = Date.now();
    if (now < autoSubmitAt || now < autoSubmitRetryAt.current) return;
    if (autoSubmitFiredFor.current === autoSubmitAt) return;
    autoSubmitFiredFor.current = autoSubmitAt;
    performSubmit()
      .then((submitted) => {
        if (!submitted) {
          // A manual submit already holds the lock; its outcome decides
          // the attempt. Do not consume the deadline — retry shortly in
          // case that submit fails.
          autoSubmitFiredFor.current = null;
          autoSubmitRetryAt.current = Date.now() + 5_000;
          return;
        }
        setError(null);
      })
      .catch(async (e) => {
        // Back off before the next attempt; the server-side sweep is
        // the ultimate fallback if the client keeps failing.
        autoSubmitFiredFor.current = null;
        autoSubmitRetryAt.current = Date.now() + 10_000;
        if (e instanceof ApiError && e.status === 409) {
          // The attempt was already closed elsewhere (sweep, another
          // tab) — resync instead of leaving stale writable UI.
          await refreshAttempt();
        }
        setError(errorDetail(e, "Could not auto-submit the quiz."));
      });
  }, [autoSubmitAt, performSubmit, refreshAttempt]);

  // Before an attempt exists there is no timed-attempt countdown, but the
  // start action still has time-dependent availability. Tick while waiting
  // so an upcoming quiz becomes startable and an open quiz closes without
  // requiring a manual reload.
  useEffect(() => {
    if (attempt !== null) return;
    const id = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, [attempt]);

  // While no attempt is loaded the server-side state can still change
  // without this page knowing: the learner may have started or submitted
  // the quiz in another tab or on another device — and staff can extend
  // the deadline or grant a per-learner extension at any time, reopening
  // a window this page's (possibly clock-skewed) copy of the quiz detail
  // considers closed. Without a refetch the page keeps showing the
  // closed-deadline start state — telling the learner the quiz "can no
  // longer be started" — even though their submission exists.
  //
  // Polling is proportionate but never permanently latched: while the
  // quiz is open it polls every 30 s; in non-open states the interval
  // doubles after each consecutive null response up to a ten-minute cap,
  // so an idle page costs at most a handful of requests per hour while a
  // staff-granted extension or clock skew can never strand discovery
  // forever. An upcoming quiz additionally wakes at the open instant so
  // the fast cadence resumes exactly when attempts can first exist.
  // Focus/visibility refetches fire immediately regardless: they are
  // user-driven and rare, so they cost no sustained traffic. Overlapping
  // requests are serialized by issue order — only the latest response may
  // apply — and any response is discarded once a manual start has begun,
  // so a slow poll can never clobber the start action's own state or
  // trigger a second focus/announcement pass for it.
  useEffect(() => {
    if (!attemptLoaded || attempt !== null || detail === null) return;
    const quiz = detail;
    let cancelled = false;
    let requestSeq = 0;
    let terminalNulls = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;

    function pollDelay(): number {
      const availability = quizSubmissionAvailability(quiz, Date.now());
      if (availability.state === "open") return 30_000;
      const backoff = Math.min(600_000, 30_000 * 2 ** terminalNulls);
      if (availability.state === "upcoming" && quiz.opens_at) {
        const openAtMs = Date.parse(quiz.opens_at);
        if (Number.isFinite(openAtMs)) {
          return Math.max(1_000, Math.min(backoff, openAtMs - Date.now() + 1_000));
        }
      }
      return backoff;
    }

    function schedule() {
      if (cancelled) return;
      // The chain is rescheduled independently of the in-flight request:
      // a slow or hung response must never stop polling. Overlaps this
      // can create are serialized by the issue-order guard in refetch.
      timer = setTimeout(() => {
        if (document.visibilityState === "visible") void refetch();
        schedule();
      }, pollDelay());
    }

    async function refetch() {
      if (cancelled) return;
      const availability = quizSubmissionAvailability(quiz, Date.now());
      const open = availability.state === "open";
      // Back off per poll issued in a non-open state, not per null
      // response — counting at issue time keeps the cadence deterministic
      // even when responses are slow, and errors back off too. The count
      // resets whenever the quiz is open again.
      if (open) {
        terminalNulls = 0;
      } else {
        terminalNulls += 1;
      }
      const seq = ++requestSeq;
      const startSeq = startCounterRef.current;
      try {
        const doc = await getLearnerQuizAttempt(cid, qid);
        if (cancelled || seq !== requestSeq) return;
        // A manual start began (or completed, or is still in flight)
        // — its own response owns attempt/draft/focus state.
        if (
          startCounterRef.current !== startSeq ||
          startInitiatedRef.current ||
          startInFlightRef.current
        )
          return;
        if (doc.attempt === null) {
          return;
        }
        terminalNulls = 0;
        const a = doc.attempt;
        const nextDrafts: Record<number, Draft> = {};
        for (const node of detail?.questions ?? []) {
          if (node.kind !== "leaf") continue;
          nextDrafts[node.id] = initialAnswerDraft(node, a.responses[String(node.id)]);
        }
        // Flag first so the transition effect can tell a discovered
        // attempt apart from the initial load — focus and a polite
        // announcement belong to the former only.
        attemptDiscoveredRef.current = true;
        setDrafts(nextDrafts);
        latest.current = { attempt: a, drafts: nextDrafts };
        responseBaseRevisions.current = initialResponseBaseRevisions(
          detail?.questions ?? [],
          a,
        );
        saveOutcomes.current = {};
        editGeneration.current = {};
        setAttempt(a);
      } catch {
        // Best-effort resync; the next tick retries.
      }
    }
    function onVisible() {
      if (document.visibilityState === "visible") void refetch();
    }
    schedule();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [attempt, attemptLoaded, detail, cid, qid]);

  // The countdown ticks once a second and also drives the auto-submit
  // check — no giant setTimeout, which overflows for very long limits.
  // Every 30 s the attempt document is refetched so a staff-granted
  // extra-time extension (which only changes server-side state) reaches
  // an idle learner before the stale deadline fires the submit.
  useEffect(() => {
    if (autoSubmitAt === null) return;
    // Milestones already passed when the timer (re)appears — including
    // after an extra-time restart — must not announce immediately.
    const initialRemaining = autoSubmitAt - Date.now();
    announcedMilestonesRef.current = new Set(
      TIME_MILESTONES.filter(([ms]) => initialRemaining <= ms).map(([ms]) => ms),
    );
    prevRemainingRef.current = null;

    function checkMilestones(t: number) {
      if (autoSubmitAt === null) return;
      const remaining = autoSubmitAt - t;
      const prev = prevRemainingRef.current;
      for (const [ms, label] of TIME_MILESTONES) {
        if (announcedMilestonesRef.current.has(ms)) continue;
        if (prev !== null && prev > ms && remaining <= ms && remaining > 0) {
          announcedMilestonesRef.current.add(ms);
          announceTime(
            `${label} remaining — the quiz submits automatically when time runs out.`,
          );
        }
      }
      prevRemainingRef.current = remaining;
    }

    if (Date.now() >= autoSubmitAt) {
      expiredRef.current = true;
    } else {
      expiredRef.current = false;
    }
    setNowMs(Date.now());
    fireAutoSubmit();
    checkMilestones(Date.now());
    let lastRefresh = Date.now();
    const id = setInterval(() => {
      const t = Date.now();
      setNowMs(t);
      checkMilestones(t);
      if (t >= autoSubmitAt) {
        expiredRef.current = true;
        fireAutoSubmit();
      }
      if (t - lastRefresh >= 30_000) {
        lastRefresh = t;
        void refreshAttempt();
      }
    }, 1000);
    return () => clearInterval(id);
  }, [autoSubmitAt, fireAutoSubmit, refreshAttempt, announceTime]);

  // Politely announce staff-granted extra time as soon as the resync
  // picks up the extended deadline — before the stale deadline would
  // have fired the submit.
  // Reset deadline/milestone tracking when the quiz route changes so a
  // different attempt's deadline is never misreported as extra time.
  useEffect(() => {
    prevDeadlineRef.current = null;
    prevAttemptStateRef.current = null;
    expiredRef.current = false;
    manualSubmitRef.current = false;
    autoSubmitFiredFor.current = null;
    autoSubmitRetryAt.current = 0;
    announcedMilestonesRef.current = new Set();
    prevRemainingRef.current = null;
    attemptDiscoveredRef.current = false;
    startInitiatedRef.current = false;
    startInFlightRef.current = false;
  }, [cid, qid]);

  useEffect(() => {
    const prev = prevDeadlineRef.current;
    if (prev !== null && autoSubmitAt !== null && autoSubmitAt > prev) {
      const minutes = Math.max(1, Math.round((autoSubmitAt - Date.now()) / 60_000));
      announceTime(
        `Additional time has been granted — about ${minutes} minute${minutes === 1 ? "" : "s"} remaining.`,
      );
    } else if (prev !== null && autoSubmitAt !== null && autoSubmitAt < prev) {
      const minutes = Math.max(1, Math.round((autoSubmitAt - Date.now()) / 60_000));
      announceTime(
        `Your time limit has been reduced — about ${minutes} minute${minutes === 1 ? "" : "s"} remaining.`,
      );
    }
    prevDeadlineRef.current = autoSubmitAt;
  }, [autoSubmitAt, announceTime]);

  // After a user-initiated start, the start button unmounts and the
  // questions appear — move focus to the first section heading so keyboard
  // and screen-reader users land in the new content instead of the
  // document body (WCAG 2.4.3). Resumed in-progress attempts on page load
  // do not steal focus because the ref is only set by the start action.
  useEffect(() => {
    if (
      startInitiatedRef.current &&
      attempt !== null &&
      attempt.state === "in_progress"
    ) {
      startInitiatedRef.current = false;
      // Paginated quizzes land on the first section heading; unpaginated
      // quizzes render no section heading, so focus falls back to the
      // always-present attempt status line.
      (sectionHeadingRef.current ?? statusRef.current)?.focus();
    }
  }, [attempt]);

  // A poll/focus-refetch discovery replaces the start panel (or the
  // closed-deadline message) with the attempt view — without focus
  // management the start button/unavailability panel unmounts and focus
  // falls to the document body with no announcement (WCAG 2.4.3, 4.1.3).
  // The announcement mirrors the visible status line's conditional
  // meaning: effective writability decides whether answers save
  // automatically or are locked (and why), and observer sessions get
  // neutral wording because the attempt is not theirs. Focus moves only
  // when it was lost with the replaced panel — when the active element
  // unmounted with it, the browser drops focus to the document body; if
  // focus sits anywhere else (a navigation link, a control outside the
  // panel) moving it would yank the user away from what they are doing,
  // so the live-region announcement alone carries the change.
  useEffect(() => {
    if (!attemptDiscoveredRef.current || attempt === null) return;
    attemptDiscoveredRef.current = false;
    const focusLost =
      document.activeElement === null ||
      document.activeElement === document.body ||
      !document.contains(document.activeElement);
    if (attempt.state === "in_progress") {
      const effectivelyWritable = observer
        ? attempt.student_writable === true
        : attempt.writable === true;
      const whose = observer ? "The quiz attempt" : "Your quiz attempt";
      if (effectivelyWritable) {
        announceTime(`${whose} is open — answers save automatically.`);
      } else if (detail?.grade_released) {
        announceTime(
          `${whose} is open — grades have been released; answers are locked.`,
        );
      } else {
        announceTime(
          `${whose} is open — the deadline has passed; answers are locked.`,
        );
      }
      if (focusLost) {
        (sectionHeadingRef.current ?? statusRef.current)?.focus();
      }
    } else {
      announceTime("The quiz was submitted and answers are now locked.");
      if (focusLost) {
        statusRef.current?.focus();
      }
    }
  }, [attempt, announceTime, observer, detail]);

  // After any transition to submitted — automatic expiry, the server
  // sweep, or a close from another tab — move focus to the submission
  // status so the read-only state is announced instead of focus being
  // lost with the removed submit controls.
  useEffect(() => {
    const state = attempt?.state ?? null;
    if (prevAttemptStateRef.current === "in_progress" && state === "submitted") {
      statusRef.current?.focus();
      // Expiry-driven transitions — local auto-submit, the server sweep,
      // or a close from another tab — all surface here. A manual submit
      // before the deadline needs no extra live message because focus
      // already moves to the status line as a direct result of the
      // learner's own action.
      if (manualSubmitRef.current) {
        // The learner's own action; focus movement is sufficient feedback.
        manualSubmitRef.current = false;
      } else if (expiredRef.current) {
        announceTime(
          "Time expired — the quiz was submitted automatically and answers are now locked.",
        );
        expiredRef.current = false;
      } else {
        // Submission observed without a local cause: server sweep or
        // another tab closed the attempt.
        announceTime("The quiz was submitted and answers are now locked.");
      }
    }
    prevAttemptStateRef.current = state;
  }, [attempt?.state, autoSubmitAt, announceTime]);

  if (error && !detail) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!detail || !attemptLoaded) {
    return <LoadingState label="Loading quiz…" />;
  }

  const writable = !observer && attempt?.writable === true;
  const startAvailability = quizSubmissionAvailability(detail, nowMs);
  const leaves = (detail.questions ?? []).filter((n) => n.kind === "leaf");
  const unansweredCount = leaves.filter((node) =>
    node.question_type === "file_upload"
      ? attempt?.responses[String(node.id)]?.has_file !== true
      : !answerIsComplete(
        node,
        drafts[node.id],
        attempt?.responses[String(node.id)] !== undefined,
        (editGeneration.current[node.id] ?? 0) > 0,
      ),
  ).length;
  const answeredCount = leaves.length - unansweredCount;
  const pendingCount = leaves.filter((node) =>
    [statuses[node.id], fileStatuses[node.id]].some(
      (state) => state === "not_saved" || state === "saving",
    ),
  ).length;
  const unsavedCount = leaves.filter((node) => {
    const textState = statuses[node.id] ?? "idle";
    const fileState = fileStatuses[node.id] ?? "idle";
    return [textState, fileState].some((state) =>
      ["not_saved", "saving", "error", "conflict", "incomplete"].includes(state),
    );
  }).length;
  const failedFileCount = leaves.filter((node) =>
    node.question_type === "file_upload" && fileStatuses[node.id] === "error",
  ).length;
  const conflictedCount = leaves.filter((node) => conflicts[node.id] !== undefined).length;
  const attentionCount = Math.max(0, unsavedCount - pendingCount);
  const saveHealthText = !writable
    ? "Answers are locked; saving is unavailable."
    : unsavedCount === 0
      ? "All entered answers are saved."
      : [
          pendingCount > 0
            ? `${pendingCount} question${pendingCount === 1 ? "" : "s"} waiting or saving`
            : null,
          attentionCount > 0
            ? `${attentionCount} question${attentionCount === 1 ? " needs" : "s need"} attention`
            : null,
        ]
          .filter((part): part is string => part !== null)
          .join("; ") + ".";
  const progressSummaryText =
    `${answeredCount} of ${leaves.length} answered · ` +
    `${unansweredCount} unanswered or incomplete`;
  const progressForSection = (quizSection: QuizSection) => {
    const sectionLeaves = [...quizSection.nodes, ...quizSection.ungroupedTail].filter(
      (node) => node.kind === "leaf",
    );
    const unanswered = sectionLeaves.filter((node) =>
      node.question_type === "file_upload"
        ? attempt?.responses[String(node.id)]?.has_file !== true
        : !answerIsComplete(
            node,
            drafts[node.id],
            attempt?.responses[String(node.id)] !== undefined,
            (editGeneration.current[node.id] ?? 0) > 0,
          ),
    ).length;
    const unsaved = sectionLeaves.filter((node) => {
      const textState = statuses[node.id] ?? "idle";
      const fileState = fileStatuses[node.id] ?? "idle";
      return [textState, fileState].some((state) =>
        ["not_saved", "saving", "error", "conflict", "incomplete"].includes(state),
      );
    }).length;
    return {
      total: sectionLeaves.length,
      answered: sectionLeaves.length - unanswered,
      unanswered,
      unsaved,
    };
  };
  const currentSectionProgress = section ? progressForSection(section) : null;
  const sectionSaveText =
    currentSectionProgress !== null && currentSectionProgress.unsaved === 0
      ? "all entered answers saved"
      : `${currentSectionProgress?.unsaved ?? 0} question${currentSectionProgress?.unsaved === 1 ? "" : "s"} unsaved or needing attention`;
  const sectionNavSummaries: Record<string, string> = {};
  if (attempt?.state === "in_progress") {
    for (const quizSection of sections) {
      const progress = progressForSection(quizSection);
      if (progress.total > 0) {
        sectionNavSummaries[quizSection.key] =
          `${progress.answered} of ${progress.total} answered · ` +
          (progress.unsaved === 0
            ? "no unsaved edits"
            : `${progress.unsaved} unsaved`);
      }
    }
  }
  const remainingMs = autoSubmitAt !== null ? autoSubmitAt - nowMs : null;

  // Post-release auto-graded leaves show right/wrong marks instead of
  // the read-only answer editor; everything else keeps QuizQuestionAnswer.
  const renderLeafAnswer = (node: LearnerQuizQuestionNode) => {
    const titleId = `quiz-question-${qid}-${node.id}-title`;
    const feedback = attempt?.answer_feedback?.[String(node.id)];
    const marked =
      attempt !== null &&
      attempt.released &&
      attempt.state === "submitted" &&
      feedback !== undefined &&
      feedback.question_type === node.question_type;
    if (marked && attempt) {
      return (
        <QuizLearnerAutoGradedResponse
          node={node}
          titleId={titleId}
          saved={attempt.responses[String(node.id)]}
          feedback={feedback}
        />
      );
    }
    return (
      <QuizQuestionAnswer
        node={node}
        titleId={titleId}
        saved={attempt?.responses[String(node.id)]}
        writable={writable && !submitBusy}
        status={statuses[node.id] ?? "idle"}
        draft={drafts[node.id] ?? initialAnswerDraft(node)}
        conflictRecovery={
          conflicts[node.id]
            ? {
                loading: conflicts[node.id].loading,
                localAnswer: draftAnswerSummary(
                  node,
                  drafts[node.id] ?? initialAnswerDraft(node),
                ),
                savedAnswer: savedConflictAnswerSummary(
                  node,
                  conflicts[node.id].serverAttempt,
                ),
                error: conflicts[node.id].error,
                canReplace:
                  payloadFromDraft(node, drafts[node.id] ?? initialAnswerDraft(node)) !== null,
                onUseSaved: () => adoptSavedConflictAnswer(node),
                onReplaceWithLocal: () => replaceConflictWithLocalAnswer(node),
                onRetry: () => void refreshConflict(node.id),
              }
            : null
        }
        maxFileSizeBytes={detail.max_file_upload_bytes}
        onDraft={(d) => onDraft(node, d)}
        onFile={(f) => void onFile(node, f)}
        fileBusy={fileBusy[node.id] === true}
        fileStatus={fileStatuses[node.id] ?? "idle"}
        fileError={fileErrors[node.id] ?? null}
        courseId={cid}
        quizId={qid}
      />
    );
  };

  const renderOutlineNode = (node: LearnerQuizQuestionNode) =>
    node.kind === "group" ? (
      <li key={node.id}>
        <h2
          className="text-lg font-semibold"
          style={{ marginLeft: `${node.depth * 1.25}rem` }}
        >
          {node.title}
        </h2>
        {node.body ? (
          <div className="text-sm text-slate-600" style={{ marginLeft: `${node.depth * 1.25}rem` }}>
            <AnnotationMarkdown text={node.body} />
          </div>
        ) : null}
      </li>
    ) : (
      <li
        key={node.id}
        className="rounded-lg border border-slate-200 bg-white p-5"
        style={{ marginLeft: `${node.depth * 1.25}rem` }}
      >
        <h3
          id={`quiz-question-${qid}-${node.id}-title`}
          tabIndex={-1}
          className="mb-2 font-semibold focus:outline-2 focus:outline-sky-600"
        >
          {node.title}
        </h3>
        {renderLeafAnswer(node)}
        {attempt !== null && attempt.released && attempt.state === "submitted" ? (
          <>
            <QuizCorrectAnswer
              node={node}
              answer={attempt.correct_answers?.[String(node.id)]}
            />
            <ReleasedQuestionGrade
              courseId={cid}
              quizId={qid}
              questionId={node.id}
              title={node.title}
              autoGraded={
                node.question_type !== null &&
                AUTO_GRADED_TYPES.has(node.question_type)
              }
              grade={attempt.grades?.[String(node.id)]}
              summaries={attempt.regrade_requests?.[String(node.id)]}
              requestsEnabled={attempt.regrade_requests_enabled}
              onFiled={onRegradeFiled}
              timeZone={attempt.time_zone}
            />
          </>
        ) : null}
      </li>
    );

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      {/* Sparse timer announcements: milestones, extra time, expiry. */}
      <div aria-live="polite" className="sr-only">
        {timeNotice ? <span key={timeNotice.n}>{timeNotice.text}</span> : null}
      </div>
      <div>
        <div className="flex items-center gap-2">
          <h1 className="text-2xl font-bold">{detail.title}</h1>
          <HelpLink slug="quizzes-learner" />
        </div>
        {detail.description ? (
          <div className="mt-2 text-sm text-slate-700">
            <AnnotationMarkdown text={detail.description} />
          </div>
        ) : null}
        <p className="mt-1 text-sm text-slate-600">
          {formatPoints(detail.points_possible)}
          {detail.opens_at ? ` · Opens ${fmtDateTime(detail.opens_at, detail.time_zone)}` : ""}
          {detail.due_at ? ` · Due ${fmtDateTime(detail.due_at, detail.time_zone)}` : ""}
          {detail.allow_late_submissions ? " · late submissions accepted" : ""}
        </p>
        {attempt ? (
          <p ref={statusRef} tabIndex={-1} className="mt-1 text-sm text-slate-600 focus:outline-2 focus:outline-sky-600">
            {attempt.state === "submitted"
              ? `Submitted ${attempt.submitted_at ? fmtDateTime(attempt.submitted_at, detail.time_zone) : ""}`
              : (observer ? attempt.student_writable === true : writable)
                ? "In progress — answers save automatically."
                : detail.grade_released
                  ? "In progress — grades have been released; answers are locked."
                  : "In progress — the deadline has passed; answers are locked."}
            {attempt.extra_time_minutes
              ? ` · ${attempt.extra_time_minutes} min extra time granted`
              : ""}
            {attempt.released && attempt.state === "submitted" && attempt.grade_totals ? (
              <>
                {` · Score ${formatScoreOutOf(attempt.grade_totals.earned, attempt.grade_totals.possible)}` +
                  (attempt.grade_totals.complete ? "" : " (some questions not yet graded)") +
                  (attempt.grade_totals.late_penalty &&
                  Number(attempt.grade_totals.late_penalty) > 0
                    ? ` · late penalty −${formatPoints(attempt.grade_totals.late_penalty)}` +
                      (attempt.grade_totals.adjusted
                        ? `, adjusted ${formatPoints(attempt.grade_totals.adjusted)}`
                        : "")
                    : "") +
                  " "}
                <HelpLink slug="quiz-auto-grading" />
              </>
            ) : (
              ""
            )}
          </p>
        ) : null}
        {attempt?.released && attempt.state === "submitted" ? (
          <p className="mt-1 text-xs text-slate-600">
            {attempt.regrade_requests_enabled && attempt.regrade_request_deadline
              ? `Regrade requests close ${formatDateTimeInTimeZone(attempt.regrade_request_deadline, attempt.time_zone)}`
              : "Regrade requests are closed"}
          </p>
        ) : null}
        {attempt !== null &&
        attempt.state === "in_progress" &&
        remainingMs !== null ? (
          <p
            role="timer"
            className={`mt-1 text-sm font-medium ${
              remainingMs <= 60_000 ? "text-red-700" : "text-slate-700"
            }`}
          >
            Time remaining: {formatRemaining(remainingMs)} — this quiz submits
            automatically when time runs out.
          </p>
        ) : null}
      </div>

      {error ? (
        <p role="alert" className="rounded border border-red-300 bg-red-50 px-4 py-2 text-sm text-red-800">
          {error}
        </p>
      ) : null}

      {attempt === null ? (
        observer ? (
          <div className="rounded-lg border border-slate-200 bg-white p-5">
            <p className="text-sm text-slate-600">
              This student has not started the quiz. Observer mode is read-only.
            </p>
          </div>
        ) : !startAvailability.canSubmit ? (
          <div className="rounded-lg border border-slate-200 bg-white p-5">
            <p className="text-sm text-slate-600">
              {startAvailability.reason ?? "This quiz is not currently accepting attempts."}
            </p>
          </div>
        ) : (
          <div className="rounded-lg border border-slate-200 bg-white p-5">
            <div className="mb-3 space-y-2 text-sm text-slate-600">
              <p>
                This quiz is open. You get one attempt — start when you are
                ready. You can keep editing your answers until the due date
                {detail.time_limit_minutes
                  ? ", or until your time limit runs out — whichever comes first (granted extra time can extend past the due date)"
                  : ""}
                .
              </p>
              {detail.time_limit_minutes ? (
                <>
                  <p className="font-medium text-slate-800">
                    Time limit: {detail.time_limit_minutes} minutes once you
                    start — the quiz submits itself when time runs out.
                  </p>
                  {(detail.extra_time_minutes ?? 0) > 0 ? (
                    <p className="text-slate-800">
                      Your instructor has granted you{" "}
                      {detail.extra_time_minutes} minutes of extra time — your
                      time limit is up to{" "}
                      {detail.time_limit_minutes + (detail.extra_time_minutes ?? 0)}{" "}
                      minutes.
                    </p>
                  ) : null}
                  <p>
                    If you have a disability accommodation or need extra time,
                    contact your instructor before you start — extra time is
                    granted by course staff.
                  </p>
                </>
              ) : null}
            </div>
            <Button variant="primary" size="lg"
              onClick={() => void onStart()}
            >
              Start quiz
            </Button>
          </div>
        )
      ) : (
        <>
          {attempt.state === "in_progress" ? (
            <section
              aria-label="Quiz progress and save status"
              className="rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-sm"
            >
              <p>
                <strong>Answers:</strong> {progressSummaryText}.
              </p>
              <p className="mt-1">
                <strong>Save status:</strong> {saveHealthText}
              </p>
              {writable && failedFileCount > 0 ? (
                <p className="mt-1">
                  Failed file uploads are not retried automatically; choose those files again.
                </p>
              ) : null}
            </section>
          ) : null}
          {paginated && sections.length > 1 && section ? (
            <QuizSectionNav
              sections={sections}
              index={safeSectionIndex}
              onSelect={goToSection}
              summaries={sectionNavSummaries}
            />
          ) : null}

          {paginated && section ? (
            <div ref={contentRef} className="space-y-4">
              {section.group ? (
                <div>
                  <h2 ref={sectionHeadingRef} tabIndex={-1} className="text-lg font-semibold outline-none focus-visible:outline-2 focus-visible:outline-sky-600">{section.group.title}</h2>
                  {section.group.body ? (
                    <div className="text-sm text-slate-600">
                      <AnnotationMarkdown text={section.group.body} />
                    </div>
                  ) : null}
                </div>
              ) : sections.length > 1 ? (
                <h2 ref={sectionHeadingRef} tabIndex={-1} className="text-lg font-semibold outline-none focus-visible:outline-2 focus-visible:outline-sky-600">{section.title}</h2>
              ) : null}
              {currentSectionProgress !== null && currentSectionProgress.total > 0 ? (
                <p className="text-sm text-slate-700">
                  This section: {currentSectionProgress.answered} of{" "}
                  {currentSectionProgress.total} answered; {currentSectionProgress.unanswered}{" "}
                  unanswered or incomplete; {sectionSaveText}.
                </p>
              ) : null}
              <ol className="space-y-6">
                {[...section.nodes, ...section.ungroupedTail].map(renderOutlineNode)}
              </ol>
            </div>
          ) : (
            <ol className="space-y-6">
              {(detail.questions ?? []).map(renderOutlineNode)}
            </ol>
          )}

          {leaves.length === 0 ? (
            <EmptyState title="No questions" description="This quiz has no questions yet." />
          ) : null}

          {attempt.state === "in_progress" && writable ? (
            <p className="rounded-md border border-slate-200 bg-white px-4 py-2 text-sm text-slate-700">
              <strong>Progress:</strong> {progressSummaryText} ·{" "}
              <strong>Save status:</strong> {saveHealthText}
            </p>
          ) : null}

          {attempt.state === "in_progress" && writable ? (
            confirmSubmit ? (
              <div className="rounded-lg border border-amber-300 bg-amber-50 p-4">
                <div className="mb-3 space-y-2 text-sm">
                  <p>
                    Submit your quiz? Pending answer edits are saved first; you will
                    not be able to change answers afterwards.
                  </p>
                  <ul className="list-disc pl-5 text-slate-700">
                    <li>
                      {unansweredCount === 0
                        ? `All ${leaves.length} questions have answers.`
                        : `${unansweredCount} of ${leaves.length} questions are unanswered or incomplete.`}
                    </li>
                    <li>
                      {unsavedCount === 0
                        ? "All entered answers are saved."
                        : `${unsavedCount} question${unsavedCount === 1 ? " has" : "s have"} unsaved, incomplete, conflicted, or failed saves.`}
                    </li>
                    {conflictedCount > 0 ? (
                      <li>
                        {conflictedCount} answer{conflictedCount === 1 ? "" : "s"} changed
                        elsewhere. Resolve each conflict before submitting so no local draft
                        is abandoned.
                      </li>
                    ) : null}
                    {failedFileCount > 0 ? (
                      <li>
                        Failed file uploads are not retried automatically — choose
                        the file again or submit without it.
                      </li>
                    ) : null}
                  </ul>
                </div>
                <div className="flex gap-3">
                  <Button variant="warning" size="lg"
                    disabled={submitBusy}
                    onClick={() => void onSubmit()}
                  >
                    {submitBusy ? "Submitting…" : "Yes, submit" }
                  </Button>
                  <Button variant="secondary" size="lg"
                    disabled={submitBusy}
                    onClick={() => setConfirmSubmit(false)}
                  >
                    Keep editing
                  </Button>
                </div>
              </div>
            ) : (
              <Button variant="primary" size="lg"
                onClick={() => setConfirmSubmit(true)}
              >
                Submit quiz
              </Button>
            )
          ) : null}
        </>
      )}
    </div>
  );
}
