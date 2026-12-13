import { useEffect, useRef, useState } from "react";

import {
  ApiError,
  saveQuizAttemptGrade,
  type QuizStaffGrade,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { formatPoints, formatScoreOutOf } from "../lib/points";


export function quizGradeSummary(grade: QuizStaffGrade | undefined | null): string {
  if (!grade || grade.state === "ungraded") return "Ungraded";
  if (grade.state === "excluded") return "Excluded";
  const src =
    grade.source === "auto" ? "Auto" : grade.source === "manual" ? "Manual" : "";
  const label = src ? `${src}: ` : "";
  return `${label}${formatScoreOutOf(grade.points ?? "—", grade.max_points)}`;
}

/** Per-question manual grade editor (score, comment, exclude, CAS). */
export interface QuizGradeEditorActions {
  save: () => void;
  saveAndNext?: () => void;
}

export function QuizGradeEditor({
  courseId,
  quizId,
  attemptId,
  questionId,
  maxPoints,
  grade,
  onSaved,
  onSaveAndNext,
  onDirtyChange,
  registerActions,
}: {
  courseId: string;
  quizId: number;
  attemptId: number;
  questionId: number;
  maxPoints: string | null;
  grade: QuizStaffGrade | undefined;
  onSaved: () => void;
  /** When present, enables the save-and-next-ungraded action/shortcut. */
  onSaveAndNext?: () => void;
  /** Reports preserved-but-unsaved local edits to the containing workspace. */
  onDirtyChange?: (dirty: boolean) => void;
  /** Registers the open editor with the workspace-level save shortcuts. */
  registerActions?: (actions: QuizGradeEditorActions | null) => void;
}) {
  const [points, setPoints] = useState(grade?.points ?? "");
  const [comment, setComment] = useState(grade?.comment ?? "");
  const [excluded, setExcluded] = useState(grade?.state === "excluded");
  const [busy, setBusy] = useState(false);
  const pointsId = `quiz-grade-points-${questionId}`;
  const commentId = `quiz-grade-comment-${questionId}`;
  const fieldTargets: FieldErrorTargets = {
    points: { id: pointsId, label: "Points" },
    comment: { id: commentId, label: "Comment" },
  };
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Could not save the grade.");
  const [savedNote, setSavedNote] = useState(false);
  // Latest known grade revision — updated from each PUT response so
  // rapid successive saves don't send a stale CAS token.
  const [revision, setRevision] = useState(grade?.revision ?? 0);
  const [savedSnapshot, setSavedSnapshot] = useState({
    points: grade?.points ?? "",
    comment: grade?.comment ?? "",
    excluded: grade?.state === "excluded",
  });
  const latestValues = useRef({ points, comment, excluded });
  const dirty =
    points !== savedSnapshot.points ||
    comment !== savedSnapshot.comment ||
    excluded !== savedSnapshot.excluded;
  const incomingRevision = grade?.revision ?? 0;
  const [appliedGradeRevision, setAppliedGradeRevision] = useState(incomingRevision);
  if (incomingRevision !== appliedGradeRevision) {
    const serverSnapshot = {
      points: grade?.points ?? "",
      comment: grade?.comment ?? "",
      excluded: grade?.state === "excluded",
    };
    setAppliedGradeRevision(incomingRevision);
    setRevision(incomingRevision);
    setSavedSnapshot(serverSnapshot);
    if (!dirty) {
      setPoints(serverSnapshot.points);
      setComment(serverSnapshot.comment);
      setExcluded(serverSnapshot.excluded);
    }
  }
  useEffect(() => {
    latestValues.current = { points, comment, excluded };
  }, [points, comment, excluded]);

  useEffect(() => {
    onDirtyChange?.(dirty);
    return () => onDirtyChange?.(false);
  }, [dirty, onDirtyChange]);

  const save = async (advance = false) => {
    setBusy(true);
    clearErrors();
    setSavedNote(false);
    try {
      const trimmed = points.trim();
      const currentPoints = grade?.points ?? "";
      const body: Parameters<typeof saveQuizAttemptGrade>[4] = {
        comment,
        excluded,
        expected_revision: revision,
      };
      if (excluded) {
        body.points = null;
      } else if (trimmed !== currentPoints) {
        // Only send points when changed: an unchanged value would flip
        // an auto grade to manual for no reason; omitting the key lets
        // the backend preserve the score on comment-only edits.
        body.points = trimmed === "" ? null : trimmed;
      }
      const saved = await saveQuizAttemptGrade(
        courseId,
        quizId,
        attemptId,
        questionId,
        body,
      );
      setRevision(saved.revision);
      setSavedSnapshot({ points, comment, excluded });
      const noNewerEdits =
        latestValues.current.points === points &&
        latestValues.current.comment === comment &&
        latestValues.current.excluded === excluded;
      if (noNewerEdits) onDirtyChange?.(false);
      setSavedNote(true);
      onSaved();
      if (advance && noNewerEdits) onSaveAndNext?.();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        // Stale CAS token — resync from the server so the next save works.
        onSaved();
      }
      applyApiError(e, fieldTargets, "Could not save the grade.");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!registerActions) return;
    registerActions({
      save: () => void save(false),
      saveAndNext: onSaveAndNext ? () => void save(true) : undefined,
    });
    return () => registerActions(null);
  });

  return (
    <div className="mt-2 space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError} className="text-sm text-red-700" />
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="font-medium">Grade:</span>
        <span>{quizGradeSummary(grade)}</span>
        {grade?.source === "manual" ? (
          <span className="text-xs text-slate-600">(staff override — autosave will not change it)</span>
        ) : null}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-slate-600">
            Points{maxPoints ? ` (max ${formatPoints(maxPoints)})` : ""}
          </span>
          <input
            type="text"
            inputMode="decimal"
            id={pointsId}
            value={points}
            disabled={excluded}
            onChange={(e) => {
              latestValues.current.points = e.target.value;
              setPoints(e.target.value);
              clearFieldError("points");
            }}
            {...fieldErrorProps(pointsId, fieldErrors.points)}
            className="w-24 rounded border border-slate-300 px-2 py-1 disabled:bg-slate-100"
            aria-label={`Points for question ${questionId}`}
          />
          <FieldErrors id={pointsId} messages={fieldErrors.points} />
        </label>
        <label className="min-w-48 flex-1 text-sm">
          <span className="mb-1 block text-slate-600">Comment</span>
          <input
            type="text"
            id={commentId}
            value={comment}
            onChange={(e) => {
              latestValues.current.comment = e.target.value;
              setComment(e.target.value);
              clearFieldError("comment");
            }}
            {...fieldErrorProps(commentId, fieldErrors.comment)}
            className="w-full rounded border border-slate-300 px-2 py-1"
            aria-label={`Grade comment for question ${questionId}`}
          />
          <FieldErrors id={commentId} messages={fieldErrors.comment} />
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={excluded}
            onChange={(e) => {
              latestValues.current.excluded = e.target.checked;
              setExcluded(e.target.checked);
            }}
          />
          Exclude
        </label>
        {excluded ? (
          <span className="w-full text-xs text-slate-600">
            Excluding clears the score; re-including requires re-entering points.
          </span>
        ) : null}
        <button
          type="button"
          disabled={busy}
          onClick={() => void save(false)}
          title="Save grade (Ctrl/⌘+S)"
          className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {busy ? "Saving…" : "Save grade"}
        </button>
        {onSaveAndNext ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void save(true)}
            title="Save and edit the next ungraded student (Ctrl/⌘+Enter)"
            className="rounded bg-slate-800 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-900 disabled:opacity-50"
          >
            Save &amp; next ungraded
          </button>
        ) : null}
      </div>
      {savedNote ? <p className="text-xs text-green-700">Grade saved.</p> : null}
    </div>
  );
}
