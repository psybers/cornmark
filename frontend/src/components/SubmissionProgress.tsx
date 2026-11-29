export function SubmissionProgress({
  submitted,
  enrolled,
}: {
  submitted: number;
  enrolled: number;
}) {
  const pct =
    enrolled > 0 ? Math.min(100, Math.round((submitted / enrolled) * 100)) : null;
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span
        role="progressbar"
        aria-label="Submissions progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct ?? undefined}
        className="inline-block h-1.5 w-20 overflow-hidden rounded bg-slate-200"
      >
        <span
          className="block h-full rounded bg-sky-600"
          style={{ width: `${pct ?? 0}%` }}
        />
      </span>
      <span className="tabular-nums text-slate-600">
        {submitted} / {enrolled}
      </span>
    </span>
  );
}
