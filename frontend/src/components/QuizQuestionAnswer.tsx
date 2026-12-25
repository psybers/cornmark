import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Button } from "./Button";

import {
  learnerQuizResponseFileUrl,
  type LearnerQuizQuestionNode,
  type LearnerQuizSavedResponse,
} from "../api/client";
import {
  fileMatchesAllowedTypes,
  fileTypeAccept,
  fileTypeSummary,
} from "../lib/quizFileTypes";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { FilePicker } from "./FilePicker";
import { InlineLink } from "./InlineLink";
import { StatusText } from "./StatusText";
import { MarkdownField } from "./MarkdownField";

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  const kibibytes = bytes / 1024;
  const mebibytes = kibibytes / 1024;
  if (Number.isInteger(mebibytes)) return `${mebibytes} MiB`;
  if (bytes >= 1024 * 1024) return `${mebibytes.toFixed(1)} MiB`;
  return `${Number.isInteger(kibibytes) ? kibibytes : kibibytes.toFixed(1)} KiB`;
}

export type QuizAnswerSaveStatus =
  | "idle"
  | "not_saved"
  | "saving"
  | "saved"
  | "error"
  | "conflict"
  | "incomplete";

export type QuizAnswerDraft =
  | { text: string }
  | { value: string }
  | { answer: boolean | null }
  | { optionIds: string[] }
  | { matches: Record<string, string> };

export function draftFromSaved(
  node: LearnerQuizQuestionNode,
  saved: LearnerQuizSavedResponse | undefined,
): QuizAnswerDraft {
  const p = saved?.payload ?? {};
  switch (node.question_type) {
    case "short_answer":
    case "essay":
      return { text: typeof p.text === "string" ? p.text : "" };
    case "numeric":
      return { value: typeof p.value === "string" ? p.value : "" };
    case "true_false":
      return { answer: typeof p.answer === "boolean" ? p.answer : null };
    case "multiple_choice":
    case "ordering": {
      const ids = Array.isArray(p.option_ids) ? (p.option_ids as string[]) : [];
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

/** Initial editable draft for a question, including ordering/matching defaults. */
export function initialAnswerDraft(
  node: LearnerQuizQuestionNode,
  saved?: LearnerQuizSavedResponse,
): QuizAnswerDraft {
  if (saved) return draftFromSaved(node, saved);
  if (node.question_type === "ordering") {
    return { optionIds: node.options.map((o) => o.id) };
  }
  if (node.question_type === "matching") {
    return { matches: {} };
  }
  return draftFromSaved(node, undefined);
}

/** Build the API payload for a draft, or null when incomplete/invalid. */
export function payloadFromDraft(
  node: LearnerQuizQuestionNode,
  draft: QuizAnswerDraft,
): Record<string, unknown> | null {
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
      const ids = (draft as { optionIds: string[] }).optionIds;
      if (ids.length === 0) return null;
      if (node.selection_mode === "single" && ids.length !== 1) return null;
      return { option_ids: ids };
    }
    case "ordering": {
      const ids = (draft as { optionIds: string[] }).optionIds;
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

function OrderingEditor({
  node,
  draft,
  onDraft,
  disabled,
}: {
  node: LearnerQuizQuestionNode;
  draft: QuizAnswerDraft;
  onDraft: (d: QuizAnswerDraft) => void;
  disabled: boolean;
}) {
  const ids = (draft as { optionIds: string[] }).optionIds;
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
          <span className="w-6 text-sm text-slate-600">{i + 1}.</span>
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

function MatchingEditor({
  node,
  draft,
  onDraft,
  disabled,
}: {
  node: LearnerQuizQuestionNode;
  draft: QuizAnswerDraft;
  onDraft: (d: QuizAnswerDraft) => void;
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

function QuestionFieldset({
  titleId,
  instruction,
  descriptionId,
  children,
}: {
  titleId: string;
  instruction: string;
  descriptionId?: string;
  children: ReactNode;
}) {
  const instructionId = `${titleId}-instruction`;
  return (
    <fieldset
      aria-labelledby={`${titleId} ${instructionId}`}
      aria-describedby={descriptionId}
      className="min-w-0"
    >
      <legend id={instructionId} className="sr-only">
        {instruction}
      </legend>
      {children}
    </fieldset>
  );
}

function ReadOnlyAnswer({
  titleId,
  descriptionId,
  children,
}: {
  titleId: string;
  descriptionId?: string;
  children: ReactNode;
}) {
  const answerLabelId = `${titleId}-answer-label`;
  return (
    <div
      role="group"
      aria-labelledby={`${titleId} ${answerLabelId}`}
      aria-describedby={descriptionId}
    >
      <span id={answerLabelId} className="sr-only">
        Answer
      </span>
      {children}
    </div>
  );
}

export interface QuizQuestionAnswerProps {
  node: LearnerQuizQuestionNode;
  titleId: string;
  saved: LearnerQuizSavedResponse | undefined;
  writable: boolean;
  status: QuizAnswerSaveStatus;
  draft: QuizAnswerDraft;
  onDraft: (draft: QuizAnswerDraft) => void;
  onFile: (file: File | null) => void;
  fileBusy: boolean;
  fileStatus: QuizAnswerSaveStatus;
  /** Server-side upload failure detail, when the API returned one. */
  fileError?: string | null;
  /** Current server version and explicit actions after a same-answer CAS conflict. */
  conflictRecovery?: {
    loading: boolean;
    localAnswer: string;
    savedAnswer: string;
    error: string | null;
    canReplace: boolean;
    /** Return true when the choice was applied; false means the panel refreshed instead. */
    onUseSaved: () => boolean;
    onReplaceWithLocal: () => boolean;
    onRetry: () => void;
  } | null;
  maxFileSizeBytes?: number;
  courseId: string;
  quizId: number;
  /** Staff preview: file uploads are shown but cannot attach bytes. */
  preview?: boolean;
}

function SaveBadge({ status }: { status: QuizAnswerSaveStatus }) {
  if (status === "idle") return null;
  const cls =
    status === "error" || status === "conflict" || status === "incomplete"
      ? "text-amber-700"
      : "text-slate-600";
  if (status === "conflict") {
    return (
      <StatusText tone="assertive" className={`text-xs ${cls}`}>
        This answer changed elsewhere. Compare the saved answer below and choose
        which version to keep.
      </StatusText>
    );
  }
  const text =
    status === "not_saved"
      ? "Not saved — autosave pending"
      : status === "saving"
        ? "Saving…"
        : status === "saved"
          ? "Saved"
          : status === "incomplete"
            ? "Incomplete — previous saved answer kept"
            : "Save failed — edit the answer to retry";
  return (
    <StatusText
      tone={status === "error" || status === "incomplete" ? "assertive" : "polite"}
      className={`text-xs ${cls}`}
    >
      {text}
    </StatusText>
  );
}

export function QuizQuestionAnswer({
  node,
  titleId,
  saved,
  writable,
  status,
  draft,
  onDraft,
  onFile,
  fileBusy,
  fileStatus,
  fileError = null,
  conflictRecovery = null,
  maxFileSizeBytes = 10 * 1024 * 1024,
  courseId,
  quizId,
  preview = false,
}: QuizQuestionAnswerProps) {
  const disabled = !writable;
  const bodyId = node.body ? `${titleId}-body` : undefined;
  const body = node.body ? (
    <div id={bodyId}>
      <AnnotationMarkdown text={node.body} />
    </div>
  ) : null;
  const [rejectedFile, setRejectedFile] = useState<string | null>(null);
  const [confirmingRemove, setConfirmingRemove] = useState(false);
  // Mirror ConfirmAction's keyboard contract for this compact inline
  // variant: focus moves to Confirm on expansion and back to Remove on
  // cancellation, with Escape dismissing.
  const removeTriggerRef = useRef<HTMLButtonElement | null>(null);
  const removeConfirmRef = useRef<HTMLButtonElement | null>(null);
  const restoreRemoveFocusRef = useRef(false);
  useEffect(() => {
    if (confirmingRemove) {
      removeConfirmRef.current?.focus();
    } else if (restoreRemoveFocusRef.current) {
      restoreRemoveFocusRef.current = false;
      removeTriggerRef.current?.focus();
    }
  }, [confirmingRemove]);

  // When the conflict panel switches to its loading state, the action that
  // triggered it unmounts. Move focus into the panel region so keyboard and
  // assistive-technology users are not dropped back to the document body.
  const conflictPanelRef = useRef<HTMLElement | null>(null);
  const conflictWasLoadingRef = useRef(false);
  const conflictLoading = Boolean(conflictRecovery?.loading);
  useEffect(() => {
    if (conflictLoading && !conflictWasLoadingRef.current) {
      conflictPanelRef.current?.focus();
    }
    conflictWasLoadingRef.current = conflictLoading;
  }, [conflictLoading]);

  const pickFile = (files: File[], allowed: string[] | null | undefined) => {
    const file = files[0];
    if (!file) return;
    if (file.size > maxFileSizeBytes) {
      setRejectedFile(
        `${file.name} is larger than the ${formatFileSize(maxFileSizeBytes)} limit. Choose a smaller file.`,
      );
      return;
    }
    // Client-side hint only — the upload endpoint re-validates.
    if (!fileMatchesAllowedTypes(file, allowed)) {
      setRejectedFile(
        `${file.name} is not an accepted file type. Allowed: ${fileTypeSummary(allowed)}.`,
      );
      return;
    }
    setRejectedFile(null);
    onFile(file);
  };

  let control: ReactNode;
  switch (node.question_type) {
    case "short_answer": {
      const d = draft as { text: string };
      control = disabled ? (
        <ReadOnlyAnswer titleId={titleId} descriptionId={bodyId}>
          <p className="whitespace-pre-wrap">{d.text || "—"}</p>
        </ReadOnlyAnswer>
      ) : (
        <textarea
          aria-labelledby={titleId}
          aria-describedby={bodyId}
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
        <ReadOnlyAnswer titleId={titleId} descriptionId={bodyId}>
          {d.text ? (
            <AnnotationMarkdown text={d.text} />
          ) : (
            <p className="text-sm text-slate-600">—</p>
          )}
        </ReadOnlyAnswer>
      ) : (
        <MarkdownField
          id={`essay-${node.id}`}
          ariaLabelledby={titleId}
          ariaDescribedby={bodyId}
          value={d.text}
          onChange={(text) => onDraft({ text })}
          rows={8}
          placeholder="Your answer (Markdown supported)"
          saveBehavior="autosave"
        />
      );
      break;
    }
    case "numeric": {
      const d = draft as { value: string };
      control = disabled ? (
        <ReadOnlyAnswer titleId={titleId} descriptionId={bodyId}>
          <p>{d.value || "—"}</p>
        </ReadOnlyAnswer>
      ) : (
        <input
          aria-labelledby={titleId}
          aria-describedby={bodyId}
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
        <ReadOnlyAnswer titleId={titleId} descriptionId={bodyId}>
          <p>{d.answer === null ? "—" : d.answer ? "True" : "False"}</p>
        </ReadOnlyAnswer>
      ) : (
        <QuestionFieldset
          titleId={titleId}
          instruction="Select true or false."
          descriptionId={bodyId}
        >
          <div className="flex gap-4">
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
        </QuestionFieldset>
      );
      break;
    }
    case "multiple_choice": {
      const d = draft as { optionIds: string[] };
      const toggle = (id: string) => {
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
        <QuestionFieldset
          titleId={titleId}
          instruction={
            node.selection_mode === "single"
              ? "Select one answer."
              : "Select all answers that apply."
          }
          descriptionId={bodyId}
        >
          <div className="space-y-1">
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
        </QuestionFieldset>
      );
      break;
    }
    case "ordering":
      control = (
        <QuestionFieldset
          titleId={titleId}
          instruction="Arrange the items in order."
          descriptionId={bodyId}
        >
          <OrderingEditor node={node} draft={draft} onDraft={onDraft} disabled={disabled} />
        </QuestionFieldset>
      );
      break;
    case "matching":
      control = (
        <QuestionFieldset
          titleId={titleId}
          instruction="Choose a match for each item."
          descriptionId={bodyId}
        >
          <MatchingEditor node={node} draft={draft} onDraft={onDraft} disabled={disabled} />
        </QuestionFieldset>
      );
      break;
    case "file_upload": {
      const hasFile = saved?.has_file ?? false;
      const pickerLabel = hasFile ? "Replace file" : "Choose file";
      const fileTypesId = `${titleId}-file-types`;
      const fileRejectionId = `${titleId}-file-rejection`;
      const uploadErrorId = `${titleId}-upload-error`;
      const fileDescription = [
        bodyId,
        fileTypesId,
        rejectedFile ? fileRejectionId : null,
        fileStatus === "error" ? uploadErrorId : null,
      ]
        .filter(Boolean)
        .join(" ");
      const rejectionMessage = rejectedFile ? (
        <StatusText id={fileRejectionId} tone="assertive" className="text-sm text-red-700">
          {rejectedFile}
        </StatusText>
      ) : null;
      const uploadErrorMessage = fileStatus === "error" ? (
        <StatusText id={uploadErrorId} tone="assertive" className="text-sm text-red-700">
          {fileError ?? "Upload failed — try again."}
        </StatusText>
      ) : null;
      if (preview) {
        control = (
          <QuestionFieldset
            titleId={titleId}
            instruction="Upload a file."
            descriptionId={bodyId}
          >
            <div className="space-y-2">
              {hasFile ? (
                <p className="text-sm">
                  Uploaded: {saved?.file_filename ?? "file"}{" "}
                  <span className="text-xs text-slate-600">(preview only)</span>{" "}
                  <Button variant="textDanger" size="sm"
                    type="button"
                    onClick={() => onFile(null)}
                  >
                    Clear
                  </Button>
                </p>
              ) : null}
              <FilePicker
                accept={fileTypeAccept(node.allowed_file_types)}
                ariaLabel={`${pickerLabel} for ${node.title}`}
                ariaDescribedby={fileDescription}
                label={pickerLabel}
                disabled={fileBusy}
                onChange={(files) => pickFile(files, node.allowed_file_types)}
              />
              <p id={fileTypesId} className="text-xs text-slate-600">
                Accepted files: {fileTypeSummary(node.allowed_file_types)}.
                {" "}Maximum file size: {formatFileSize(maxFileSizeBytes)}.
              </p>
              {rejectionMessage}
              {uploadErrorMessage}
              <p className="text-xs text-slate-600">Preview only — files are not uploaded.</p>
            </div>
          </QuestionFieldset>
        );
        break;
      }
      control = (
        <QuestionFieldset
          titleId={titleId}
          instruction="Upload a file."
          descriptionId={bodyId}
        >
          <div className="space-y-2">
            {hasFile ? (
              <p className="text-sm">
                Uploaded: {saved?.file_filename ?? "file"}{" "}
                {saved?.file_filename ? (
                  <InlineLink
                    href={learnerQuizResponseFileUrl(courseId, quizId, node.id)}
                  >
                    Download
                  </InlineLink>
                ) : null}
                {!disabled ? (
                  confirmingRemove ? (
                    <span
                      className="inline-flex items-center gap-2 text-xs"
                      onKeyDown={(event) => {
                        if (event.key === "Escape" && !fileBusy) {
                          restoreRemoveFocusRef.current = true;
                          setConfirmingRemove(false);
                        }
                      }}
                    >
                      <span className="text-slate-700">Remove this file?</span>
                      <Button variant="textDanger" size="sm"
                        ref={removeConfirmRef}
                        type="button"
                        disabled={fileBusy}
                        onClick={() => {
                          setConfirmingRemove(false);
                          onFile(null);
                        }}
                      >
                        Confirm
                      </Button>
                      <Button variant="subtle" size="sm"
                        type="button"
                        onClick={() => {
                          restoreRemoveFocusRef.current = true;
                          setConfirmingRemove(false);
                        }}
                      >
                        Keep
                      </Button>
                    </span>
                  ) : (
                    <>
                      {" "}
                      <button
                        ref={removeTriggerRef}
                        type="button"
                        disabled={fileBusy}
                        aria-expanded={confirmingRemove}
                        onClick={() => setConfirmingRemove(true)}
                        className="text-red-700 underline disabled:opacity-50"
                      >
                        Remove
                      </button>
                    </>
                  )
                ) : null}
              </p>
            ) : null}
            {!disabled && (
              <div className="space-y-1">
                <div className="flex items-center gap-3">
                  <FilePicker
                    accept={fileTypeAccept(node.allowed_file_types)}
                    ariaLabel={`${pickerLabel} for ${node.title}`}
                    ariaDescribedby={fileDescription}
                    label={pickerLabel}
                    disabled={fileBusy}
                    onChange={(files) => pickFile(files, node.allowed_file_types)}
                  />
                  {fileBusy ? (
                    <StatusText tone="polite" className="text-sm text-slate-600">
                      Uploading…
                    </StatusText>
                  ) : null}
                </div>
                <p id={fileTypesId} className="text-xs text-slate-600">
                  Accepted files: {fileTypeSummary(node.allowed_file_types)}.
                  {" "}Maximum file size: {formatFileSize(maxFileSizeBytes)}.
                  {" "}Uploads immediately when selected.
                </p>
                {rejectionMessage}
              </div>
            )}
            {uploadErrorMessage}
          </div>
        </QuestionFieldset>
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
      {status === "conflict" && conflictRecovery ? (
        <section
          ref={conflictPanelRef}
          tabIndex={-1}
          aria-label={`Resolve changed answer for ${node.title}`}
          className="space-y-3 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm focus:outline-2 focus:outline-sky-600"
        >
          <p className="font-medium text-slate-900">
            Your edits remain local until you choose a version. Other question
            drafts are unchanged.
          </p>
          {conflictRecovery.loading ? (
            <StatusText className="text-sm text-slate-700">
              Fetching the latest saved answer…
            </StatusText>
          ) : conflictRecovery.error ? (
            <div>
              <StatusText tone="assertive" className="text-sm text-red-800">
                {conflictRecovery.error}
              </StatusText>
              <Button variant="secondary" size="sm" type="button" onClick={conflictRecovery.onRetry}>
                Retry fetching saved answer
              </Button>
            </div>
          ) : (
            <>
              <dl className="grid gap-2 sm:grid-cols-2">
                <div className="rounded border border-amber-200 bg-white p-2">
                  <dt className="font-semibold">Your local answer</dt>
                  <dd className="whitespace-pre-wrap break-words">{conflictRecovery.localAnswer}</dd>
                </div>
                <div className="rounded border border-amber-200 bg-white p-2">
                  <dt className="font-semibold">Latest saved answer</dt>
                  <dd className="whitespace-pre-wrap break-words">{conflictRecovery.savedAnswer}</dd>
                </div>
              </dl>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  type="button"
                  disabled={conflictRecovery.loading}
                  onClick={() => {
                    if (conflictRecovery.onUseSaved()) {
                      document.getElementById(titleId)?.focus();
                    }
                  }}
                >
                  Use saved answer
                </Button>
                <Button
                  variant="warning"
                  size="sm"
                  type="button"
                  disabled={!conflictRecovery.canReplace || conflictRecovery.loading}
                  onClick={() => {
                    if (conflictRecovery.onReplaceWithLocal()) {
                      document.getElementById(titleId)?.focus();
                    }
                  }}
                >
                  Save my local answer instead
                </Button>
              </div>
              {!conflictRecovery.canReplace ? (
                <p className="text-xs text-slate-700">
                  Complete your local answer before replacing the saved version.
                </p>
              ) : null}
            </>
          )}
        </section>
      ) : null}
      {node.question_type === "file_upload" ? (
        // File failures are already announced by the upload-error alert; the
        // badge only covers in-progress/completed transitions here.
        fileStatus === "saving" || fileStatus === "saved" || fileStatus === "not_saved" ? (
          <SaveBadge status={fileStatus} />
        ) : null
      ) : (
        <SaveBadge status={status} />
      )}
    </div>
  );
}
