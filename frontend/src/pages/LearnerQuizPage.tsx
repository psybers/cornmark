import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  createLearnerQuizRegradeRequest,
  deleteLearnerQuizResponseFile,
  getLearnerQuiz,
  getLearnerQuizAttempt,
  learnerQuizResponseFileUrl,
  saveLearnerQuizResponse,
  startLearnerQuizAttempt,
  submitLearnerQuizAttempt,
  uploadLearnerQuizResponseFile,
  type LearnerQuizDetail,
  type LearnerQuizQuestionNode,
  type LearnerQuizSavedResponse,
  type LearnerQuizAttemptView,
  type LearnerQuizGrade,
  type LearnerQuizRegradeSummary,
} from "../api/client";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import { FilePicker } from "../components/FilePicker";
import { MarkdownField } from "../components/MarkdownField";
import {
  RegradeDisputeForm,
  RegradeRequestStatus,
} from "../components/RegradeRequestStatus";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

const AUTOSAVE_DELAY_MS = 800;

type SaveStatus = "idle" | "saving" | "saved" | "error" | "conflict" | "incomplete";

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

function fmtDateTime(value: string | null): string {
  if (!value) return "";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString();
}

// --- per-type draft extraction ----------------------------------------------

type Draft =
  | { text: string }
  | { value: string }
  | { answer: boolean | null }
  | { optionIds: number[] }
  | { matches: Record<string, string> };

function draftFromSaved(
  node: LearnerQuizQuestionNode,
  saved: LearnerQuizSavedResponse | undefined,
): Draft {
  const p = saved?.payload ?? {};
  switch (node.question_type) {
    case "short_answer":
    case "essay":
      return { text: typeof p.text === "string" ? p.text : "" };
    case "numeric":
      return { value: typeof p.value === "string" ? p.value : "" };
    case "true_false":
      return { answer: typeof p.answer === "boolean" ? p.answer : null as boolean | null };
    case "multiple_choice":
    case "ordering": {
      const ids = Array.isArray(p.option_ids) ? (p.option_ids as number[]) : [];
      return { optionIds: ids };
    }
    case "matching": {
      const matches = (p.matches ?? {}) as Record<string, string>;
      return { matches };
    }
    default:
      return { text: "" };
  }
}

/** Build the API payload for a draft, or null when incomplete/invalid. */
function payloadFromDraft(node: LearnerQuizQuestionNode, draft: Draft): Record<string, unknown> | null {
  switch (node.question_type) {
    case "short_answer":
    case "essay":
      return { text: (draft as { text: string }).text };
    case "numeric": {
      const value = (draft as { value: string }).value.trim();
      return value === "" ? null : { value };
    }
    case "true_false": {
      const answer = (draft as { answer: boolean | null }).answer;
      return answer === null ? null : { answer };
    }
    case "multiple_choice": {
      const ids = (draft as { optionIds: number[] }).optionIds;
      if (ids.length === 0) return null;
      if (node.selection_mode === "single" && ids.length !== 1) return null;
      return { option_ids: ids };
    }
    case "ordering": {
      const ids = (draft as { optionIds: number[] }).optionIds;
      const all = node.options.map((o) => o.id);
      if (ids.length !== all.length || !all.every((id) => ids.includes(id))) return null;
      return { option_ids: ids };
    }
    case "matching": {
      const matches = (draft as { matches: Record<string, string> }).matches;
      if (node.match_lefts.length === 0) return null;
      for (const left of node.match_lefts) {
        if (!matches[String(left.id)]) return null;
      }
      return { matches };
    }
    default:
      return null;
  }
}

// --- question renderers ------------------------------------------------------

interface QuestionProps {
  node: LearnerQuizQuestionNode;
  saved: LearnerQuizSavedResponse | undefined;
  writable: boolean;
  status: SaveStatus;
  draft: Draft;
  onDraft: (draft: Draft) => void;
  onFile: (file: File | null) => void;
  fileBusy: boolean;
  fileStatus: SaveStatus;
  courseId: string;
  quizId: number;
}

function OrderingEditor({ node, draft, onDraft, disabled }: {
  node: LearnerQuizQuestionNode;
  draft: Draft;
  onDraft: (d: Draft) => void;
  disabled: boolean;
}) {
  const ids = (draft as { optionIds: number[] }).optionIds;
  const byId = useMemo(() => new Map(node.options.map((o) => [o.id, o])), [node.options]);
  const move = (index: number, delta: number) => {
    const next = [...ids];
    const j = index + delta;
    if (j < 0 || j >= next.length) return;
    [next[index], next[j]] = [next[j], next[index]];
    onDraft({ optionIds: next });
  };
  return (
    <ol className="space-y-2">
      {ids.map((id, i) => (
        <li key={id} className="flex items-center gap-2 rounded border border-slate-200 px-3 py-2">
          <span className="w-6 text-sm text-slate-500">{i + 1}.</span>
          <span className="flex-1">{byId.get(id)?.text ?? `#${id}`}</span>
          {!disabled && (
            <span className="flex gap-1">
              <button type="button" aria-label={`Move ${byId.get(id)?.text ?? id} up`}
                disabled={i === 0} onClick={() => move(i, -1)}
                className="rounded border px-2 py-0.5 text-sm disabled:opacity-40">↑</button>
              <button type="button" aria-label={`Move ${byId.get(id)?.text ?? id} down`}
                disabled={i === ids.length - 1} onClick={() => move(i, 1)}
                className="rounded border px-2 py-0.5 text-sm disabled:opacity-40">↓</button>
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}

function MatchingEditor({ node, draft, onDraft, disabled }: {
  node: LearnerQuizQuestionNode;
  draft: Draft;
  onDraft: (d: Draft) => void;
  disabled: boolean;
}) {
  const matches = (draft as { matches: Record<string, string> }).matches;
  const set = (leftId: number, right: string) =>
    onDraft({ matches: { ...matches, [String(leftId)]: right } });
  const usedRights = new Set(
    Object.values(matches).filter((r): r is string => typeof r === "string" && r !== ""),
  );
  return (
    <div className="space-y-2">
      {node.match_lefts.map((left) => (
        <div key={left.id} className="flex items-center gap-3">
          <span className="flex-1">{left.text}</span>
          {disabled ? (
            <span>{matches[String(left.id)] ?? "—"}</span>
          ) : (
            <select
              aria-label={`Match for ${left.text}`}
              value={matches[String(left.id)] ?? ""}
              onChange={(e) => set(left.id, e.target.value)}
              className="rounded border border-slate-300 px-2 py-1"
            >
              <option value="">Select…</option>
              {node.match_rights.map((r) => {
                const taken = usedRights.has(r) && matches[String(left.id)] !== r;
                return (
                  <option key={r} value={r} disabled={taken}>
                    {r}
                  </option>
                );
              })}
            </select>
          )}
        </div>
      ))}
    </div>
  );
}

function QuestionBody({
  node, saved, writable, status, draft, onDraft, onFile, fileBusy, fileStatus,
  courseId, quizId,
}: QuestionProps) {
  const disabled = !writable || status === "conflict";
  const body = node.body ? <AnnotationMarkdown text={node.body} /> : null;

  let control: ReactNode;
  switch (node.question_type) {
    case "short_answer": {
      const d = draft as { text: string };
      control = disabled ? (
        <p className="whitespace-pre-wrap">{d.text || "—"}</p>
      ) : (
        <textarea
          aria-label={node.title}
          value={d.text}
          onChange={(e) => onDraft({ text: e.target.value })}
          rows={2}
          className="w-full rounded border border-slate-300 px-3 py-2"
        />
      );
      break;
    }
    case "essay": {
      const d = draft as { text: string };
      control = disabled ? (
        d.text ? (
          <AnnotationMarkdown text={d.text} />
        ) : (
          <p className="text-sm text-slate-500">—</p>
        )
      ) : (
        <MarkdownField
          id={`essay-${node.id}`}
          ariaLabel={node.title}
          value={d.text}
          onChange={(text) => onDraft({ text })}
          rows={8}
          placeholder="Your answer (Markdown supported)"
        />
      );
      break;
    }
    case "numeric": {
      const d = draft as { value: string };
      control = disabled ? (
        <p>{d.value || "—"}</p>
      ) : (
        <input
          aria-label={node.title}
          value={d.value}
          onChange={(e) => onDraft({ value: e.target.value })}
          inputMode="decimal"
          className="w-40 rounded border border-slate-300 px-3 py-2"
        />
      );
      break;
    }
    case "true_false": {
      const d = draft as { answer: boolean | null };
      control = disabled ? (
        <p>{d.answer === null ? "—" : d.answer ? "True" : "False"}</p>
      ) : (
        <div className="flex gap-4" role="radiogroup" aria-label={node.title}>
          {[true, false].map((v) => (
            <label key={String(v)} className="flex items-center gap-1">
              <input
                type="radio"
                name={`tf-${node.id}`}
                checked={d.answer === v}
                onChange={() => onDraft({ answer: v })}
              />
              {v ? "True" : "False"}
            </label>
          ))}
        </div>
      );
      break;
    }
    case "multiple_choice": {
      const d = draft as { optionIds: number[] };
      const toggle = (id: number) => {
        if (node.selection_mode === "single") {
          onDraft({ optionIds: [id] });
          return;
        }
        onDraft({
          optionIds: d.optionIds.includes(id)
            ? d.optionIds.filter((x) => x !== id)
            : [...d.optionIds, id],
        });
      };
      control = (
        <div className="space-y-1" role="group" aria-label={node.title}>
          {node.options.map((opt) => (
            <label key={opt.id} className="flex items-center gap-2">
              <input
                type={node.selection_mode === "single" ? "radio" : "checkbox"}
                name={`mc-${node.id}`}
                checked={d.optionIds.includes(opt.id)}
                disabled={disabled}
                onChange={() => toggle(opt.id)}
              />
              {opt.text}
            </label>
          ))}
        </div>
      );
      break;
    }
    case "ordering":
      control = <OrderingEditor node={node} draft={draft} onDraft={onDraft} disabled={disabled} />;
      break;
    case "matching":
      control = <MatchingEditor node={node} draft={draft} onDraft={onDraft} disabled={disabled} />;
      break;
    case "file_upload": {
      const hasFile = saved?.has_file ?? false;
      control = (
        <div className="space-y-2">
          {hasFile ? (
            <p className="text-sm">
              Uploaded: {saved?.file_filename ?? "file"}{" "}
              {saved?.file_filename ? (
                <a
                  className="text-sky-700 underline"
                  href={learnerQuizResponseFileUrl(courseId, quizId, node.id)}
                >
                  Download
                </a>
              ) : null}
              {!disabled ? (
                <>
                  {" "}
                  <button
                    type="button"
                    disabled={fileBusy}
                    onClick={() => onFile(null)}
                    className="text-red-700 underline disabled:opacity-50"
                  >
                    Remove
                  </button>
                </>
              ) : null}
            </p>
          ) : null}
          {!disabled && (
            <div className="flex items-center gap-3">
              <FilePicker
                accept=".pdf,.png,.jpg,.jpeg,.gif,.webp,.csv,.txt,.md,.docx,.xlsx,.pptx"
                ariaLabel={`Upload file for ${node.title}`}
                label={hasFile ? "Replace file" : "Choose file"}
                disabled={fileBusy}
                onChange={(files) => {
                  if (files.length > 0) onFile(files[0]);
                }}
              />
              {fileBusy ? <span className="text-sm text-slate-500">Uploading…</span> : null}
            </div>
          )}
          {fileStatus === "error" && (
            <p className="text-sm text-red-700">Upload failed — try again.</p>
          )}
        </div>
      );
      break;
    }
    default:
      control = null;
  }

  return (
    <div className="space-y-2">
      {body}
      {control}
      {node.question_type !== "file_upload" && <SaveBadge status={status} />}
    </div>
  );
}

function ReleasedGrade({ grade }: { grade: LearnerQuizGrade | undefined }) {
  if (!grade) {
    return <p className="mt-1 text-xs text-slate-500">Not yet graded.</p>;
  }
  if (grade.state === "excluded") {
    return (
      <p className="mt-1 text-xs text-slate-500">
        This question was excluded from grading.
      </p>
    );
  }
  if (grade.state !== "graded" || grade.points === null) {
    return <p className="mt-1 text-xs text-slate-500">Not yet graded.</p>;
  }
  return (
    <p className="mt-1 text-sm">
      <span className="font-medium">
        Score: {grade.points} / {grade.max_points}
      </span>
      {grade.comment ? (
        <span className="ml-2 text-slate-600">— {grade.comment}</span>
      ) : null}
    </p>
  );
}

/** Released grade plus the learner's regrade-request status/dispute UI. */
function ReleasedQuestionGrade({
  courseId,
  quizId,
  questionId,
  title,
  grade,
  summary,
  onFiled,
}: {
  courseId: string;
  quizId: number;
  questionId: number;
  title: string;
  grade: LearnerQuizGrade | undefined;
  summary: LearnerQuizRegradeSummary | undefined;
  onFiled: (questionId: number, summary: LearnerQuizRegradeSummary) => void;
}) {
  // A dispute needs a decided grade to contest (graded or excluded);
  // re-disputes are only allowed after a denied resolution (ADR 0085).
  const canDispute =
    grade !== undefined &&
    grade.state !== "ungraded" &&
    (summary === undefined || summary.status === "denied");
  const [disputing, setDisputing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [disputeError, setDisputeError] = useState<string | null>(null);

  async function submitDispute(reason: string) {
    setBusy(true);
    setDisputeError(null);
    try {
      const created = await createLearnerQuizRegradeRequest(courseId, quizId, {
        question_id: questionId,
        reason,
      });
      onFiled(questionId, created);
      setDisputing(false);
    } catch (e) {
      setDisputeError(e instanceof ApiError ? e.message : "Could not file the request.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <ReleasedGrade grade={grade} />
      {disputing ? (
        <RegradeDisputeForm
          itemLabel={title}
          busy={busy}
          error={disputeError}
          onSubmit={(reason) => void submitDispute(reason)}
          onCancel={() => {
            setDisputing(false);
            setDisputeError(null);
          }}
        />
      ) : (
        <RegradeRequestStatus
          summary={summary ?? null}
          canDispute={canDispute}
          onDispute={() => setDisputing(true)}
        />
      )}
    </div>
  );
}

function SaveBadge({ status }: { status: SaveStatus }) {
  if (status === "idle") return null;
  const cls =
    status === "error" || status === "conflict" || status === "incomplete"
      ? "text-amber-700"
      : "text-slate-500";
  if (status === "conflict") {
    return (
      <p className={`text-xs ${cls}`}>
        Changed elsewhere —{" "}
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="underline"
        >
          reload
        </button>{" "}
        to continue (unsaved edits in other questions will be lost)
      </p>
    );
  }
  const text =
    status === "saving"
      ? "Saving…"
      : status === "saved"
        ? "Saved"
        : status === "incomplete"
          ? "Incomplete — previous saved answer kept"
          : "Save failed — edit the answer to retry";
  return <p className={`text-xs ${cls}`}>{text}</p>;
}

// --- page --------------------------------------------------------------------

export function LearnerQuizPage() {
  usePageTitle("Quiz");
  const { courseId, quizId } = useParams<{ courseId: string; quizId: string }>();
  const qid = Number(quizId);
  const cid = courseId ?? "";

  const [detail, setDetail] = useState<LearnerQuizDetail | null>(null);
  const [attempt, setAttempt] = useState<LearnerQuizAttemptView | null>(null);
  const [attemptLoaded, setAttemptLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [statuses, setStatuses] = useState<Record<number, SaveStatus>>({});
  const [fileBusy, setFileBusy] = useState<Record<number, boolean>>({});
  const [fileStatuses, setFileStatuses] = useState<Record<number, SaveStatus>>({});
  const [confirmSubmit, setConfirmSubmit] = useState(false);
  const [submitBusy, setSubmitBusy] = useState(false);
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
  const inFlight = useRef<Record<number, Promise<void>>>({});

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
      const a = att.attempt;
      setAttempt(a);
      setAttemptLoaded(true);
      const nextDrafts: Record<number, Draft> = {};
      for (const node of quiz.questions) {
        if (node.kind !== "leaf") continue;
        const saved = a?.responses[String(node.id)];
        nextDrafts[node.id] = draftFromSaved(node, saved);
        if (node.question_type === "ordering" && !saved) {
          nextDrafts[node.id] = {
            optionIds: node.options.map((o) => o.id),
          };
        }
        if (node.question_type === "matching" && !saved) {
          nextDrafts[node.id] = { matches: {} };
        }
      }
      setDrafts(nextDrafts);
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

  const setStatus = useCallback((qidKey: number, s: SaveStatus) => {
    setStatuses((prev) => ({ ...prev, [qidKey]: s }));
  }, []);

  const doSave = useCallback(
    async (node: LearnerQuizQuestionNode) => {
      const { attempt: att, drafts: currentDrafts } = latest.current;
      if (!att || !att.writable) return;
      const draft = currentDrafts[node.id];
      if (!draft) return;
      const payload = payloadFromDraft(node, draft);
      const saved = att.responses[String(node.id)];
      if (payload === null) {
        // Incomplete drafts cannot be cleared server-side — keep the
        // last saved answer and say so instead of silently diverging.
        setStatus(node.id, saved ? "incomplete" : "idle");
        return;
      }
      // Skip no-op saves (payload identical to last saved).
      if (saved && JSON.stringify(saved.payload) === JSON.stringify(payload)) {
        setStatus(node.id, "saved");
        return;
      }
      setStatus(node.id, "saving");
      try {
        const res = await saveLearnerQuizResponse(
          cid,
          qid,
          node.id,
          payload,
          saved?.revision,
        );
        if (res.attempt) {
          const merged = latest.current.attempt
            ? mergeAttempts(latest.current.attempt, res.attempt)
            : res.attempt;
          setAttempt(merged);
          latest.current.attempt = merged;
        }
        setStatus(node.id, "saved");
      } catch (e) {
        setStatus(node.id, e instanceof ApiError && e.status === 409 ? "conflict" : "error");
      }
    },
    [cid, qid, setStatus],
  );

  // Serialize saves per question: each PUT returns a whole-attempt
  // snapshot, so overlapping saves for the same question could send a
  // stale CAS revision.
  const saveNow = useCallback(
    (node: LearnerQuizQuestionNode): Promise<void> => {
      const job = (inFlight.current[node.id] ?? Promise.resolve()).then(() =>
        doSave(node),
      );
      inFlight.current[node.id] = job;
      return job;
    },
    [doSave],
  );

  const onDraft = useCallback(
    (node: LearnerQuizQuestionNode, draft: Draft) => {
      setDrafts((prev) => ({ ...prev, [node.id]: draft }));
      latest.current.drafts = { ...latest.current.drafts, [node.id]: draft };
      if (!latest.current.attempt?.writable || node.question_type === "file_upload") return;
      const existing = timers.current[node.id];
      if (existing) clearTimeout(existing);
      timers.current[node.id] = setTimeout(() => {
        void saveNow(node);
      }, AUTOSAVE_DELAY_MS);
    },
    [saveNow],
  );

  const onFile = useCallback(
    async (node: LearnerQuizQuestionNode, file: File | null) => {
      setFileBusy((p) => ({ ...p, [node.id]: true }));
      setFileStatuses((p) => ({ ...p, [node.id]: "saving" }));
      try {
        if (file) {
          await uploadLearnerQuizResponseFile(cid, qid, node.id, file);
        } else {
          await deleteLearnerQuizResponseFile(cid, qid, node.id);
        }
        const att = await getLearnerQuizAttempt(cid, qid);
        if (att.attempt) setAttempt(att.attempt);
        setFileStatuses((p) => ({ ...p, [node.id]: "saved" }));
      } catch {
        setFileStatuses((p) => ({ ...p, [node.id]: "error" }));
      } finally {
        setFileBusy((p) => ({ ...p, [node.id]: false }));
      }
    },
    [cid, qid],
  );

  const onStart = useCallback(async () => {
    try {
      const res = await startLearnerQuizAttempt(cid, qid);
      if (res.attempt) {
        setAttempt(res.attempt);
        const savedDrafts: Record<number, Draft> = {};
        for (const node of detail?.questions ?? []) {
          if (node.kind !== "leaf") continue;
          const saved = res.attempt.responses[String(node.id)];
          savedDrafts[node.id] = draftFromSaved(node, saved);
          if (node.question_type === "ordering" && !saved) {
            savedDrafts[node.id] = { optionIds: node.options.map((o) => o.id) };
          }
        }
        setDrafts((prev) => ({ ...prev, ...savedDrafts }));
        latest.current.attempt = res.attempt;
        setError(null);
      }
    } catch (e) {
      setError(errorDetail(e, "Could not start the quiz."));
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
                [String(questionId)]: summary,
              },
            }
          : prev,
      );
    },
    [],
  );

  const onSubmit = useCallback(async () => {
    setSubmitBusy(true);
    try {
      // Flush pending autosaves AND in-flight saves so the last
      // edits are captured before the attempt freezes.
      for (const [key, t] of Object.entries(timers.current)) {
        clearTimeout(t);
        delete timers.current[Number(key)];
        const node = detail?.questions.find((n) => n.id === Number(key));
        if (node) await saveNow(node);
      }
      await Promise.allSettled(Object.values(inFlight.current));
      const res = await submitLearnerQuizAttempt(cid, qid);
      if (res.attempt) {
        setAttempt(res.attempt);
        latest.current.attempt = res.attempt;
      }
      setConfirmSubmit(false);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Could not submit the quiz."));
    } finally {
      setSubmitBusy(false);
    }
  }, [cid, detail, qid, saveNow]);

  if (error && !detail) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!detail || !attemptLoaded) {
    return <LoadingState label="Loading quiz…" />;
  }

  const writable = attempt?.writable === true;
  const leaves = (detail.questions ?? []).filter((n) => n.kind === "leaf");

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{detail.title}</h1>
        {detail.description ? (
          <div className="mt-2 text-sm text-slate-700">
            <AnnotationMarkdown text={detail.description} />
          </div>
        ) : null}
        <p className="mt-1 text-sm text-slate-600">
          {detail.points_possible} points
          {detail.opens_at ? ` · Opens ${fmtDateTime(detail.opens_at)}` : ""}
          {detail.due_at ? ` · Due ${fmtDateTime(detail.due_at)}` : ""}
        </p>
        {attempt ? (
          <p className="mt-1 text-sm text-slate-600">
            {attempt.state === "submitted"
              ? `Submitted ${attempt.submitted_at ? fmtDateTime(attempt.submitted_at) : ""}`
              : writable
                ? "In progress — answers save automatically."
                : "In progress — the deadline has passed; answers are locked."}
            {attempt.released && attempt.state === "submitted" && attempt.grade_totals
              ? ` · Score ${attempt.grade_totals.earned} / ${attempt.grade_totals.possible}` +
                (attempt.grade_totals.complete ? "" : " (some questions not yet graded)")
              : ""}
          </p>
        ) : null}
      </div>

      {error ? (
        <p role="alert" className="rounded border border-red-300 bg-red-50 px-4 py-2 text-sm text-red-800">
          {error}
        </p>
      ) : null}

      {attempt === null ? (
        <div className="rounded-lg border border-slate-200 bg-white p-5">
          <p className="mb-3 text-sm text-slate-600">
            This quiz is open. Start when you are ready — you can keep editing
            your answers until the due date.
          </p>
          <button
            type="button"
            onClick={() => void onStart()}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
          >
            Start quiz
          </button>
        </div>
      ) : (
        <>
          <ol className="space-y-6">
            {(detail.questions ?? []).map((node) =>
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
                  <h3 className="mb-2 font-semibold">{node.title}</h3>
                  <QuestionBody
                    node={node}
                    saved={attempt.responses[String(node.id)]}
                    writable={writable}
                    status={statuses[node.id] ?? "idle"}
                    draft={drafts[node.id] ?? draftFromSaved(node, undefined)}
                    onDraft={(d) => onDraft(node, d)}
                    onFile={(f) => void onFile(node, f)}
                    fileBusy={fileBusy[node.id] === true}
                    fileStatus={fileStatuses[node.id] ?? "idle"}
                    courseId={cid}
                    quizId={qid}
                  />
                  {attempt.released && attempt.state === "submitted" ? (
                    <ReleasedQuestionGrade
                      courseId={cid}
                      quizId={qid}
                      questionId={node.id}
                      title={node.title}
                      grade={attempt.grades?.[String(node.id)]}
                      summary={attempt.regrade_requests?.[String(node.id)]}
                      onFiled={onRegradeFiled}
                    />
                  ) : null}
                </li>
              ),
            )}
          </ol>

          {leaves.length === 0 ? (
            <EmptyState title="No questions" description="This quiz has no questions yet." />
          ) : null}

          {attempt.state === "in_progress" && writable ? (
            confirmSubmit ? (
              <div className="rounded-lg border border-amber-300 bg-amber-50 p-4">
                <p className="mb-3 text-sm">
                  Submit your quiz? You will not be able to change answers afterwards.
                </p>
                <div className="flex gap-3">
                  <button
                    type="button"
                    disabled={submitBusy}
                    onClick={() => void onSubmit()}
                    className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                  >
                    {submitBusy ? "Submitting…" : "Yes, submit" }
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmSubmit(false)}
                    className="rounded border border-slate-300 px-4 py-2 text-sm"
                  >
                    Keep editing
                  </button>
                </div>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmSubmit(true)}
                className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
              >
                Submit quiz
              </button>
            )
          ) : null}
        </>
      )}
    </div>
  );
}
