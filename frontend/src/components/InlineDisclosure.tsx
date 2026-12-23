import type { ReactNode } from "react";

/**
 * Compact keyboard/touch-operable supplemental disclosure.
 *
 * Native details/summary supplies the complete keyboard contract without a
 * hover-dependent tooltip. Content remains visible until the summary is
 * activated again, so it does not disappear while the user reads or copies it.
 */
export function InlineDisclosure({
  summary,
  children,
  className,
}: {
  summary: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <details className={className}>
      <summary className="cursor-pointer select-none py-1 text-slate-600 underline decoration-slate-400 underline-offset-2 hover:text-slate-800">
        {summary}
      </summary>
      <div className="mt-1 rounded border border-slate-200 bg-slate-50 px-2 py-1 text-slate-700">
        {children}
      </div>
    </details>
  );
}
