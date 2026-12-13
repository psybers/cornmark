import { formatPoints } from "../lib/points";


/**
 * Shared learner-facing feedback presentation: one visual hierarchy for
 * score, rubric/comment feedback, and correctness across exams, PDF
 * assignments, quizzes, and projects (UX unification — the underlying
 * data differs per assessment type, but equivalent information should
 * look equivalent).
 */


/** Labeled block for free-text instructor feedback on a graded item. */
export function InstructorComment({ comment }: { comment: string }) {
  return (
    <div className="rounded border border-slate-200 px-3 py-2">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
        Instructor comment
      </p>
      <p className="mt-1 whitespace-pre-wrap text-sm text-slate-800">{comment}</p>
    </div>
  );
}

/**
 * Score line in the shared "earned / available point units" form. `maxPoints`
 * may be null when the item carries no point value.
 */
export function ScoreLine({
  score,
  maxPoints,
  className = "",
}: {
  score: string;
  maxPoints: string | null;
  className?: string;
}) {
  return (
    <span className={`text-sm ${className}`}>
      <span className="font-semibold text-slate-900">{score}</span>
      {maxPoints !== null ? ` / ${formatPoints(maxPoints)}` : ""}
    </span>
  );
}
