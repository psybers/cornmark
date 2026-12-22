import type { ReactNode } from "react";
import { Link } from "react-router";

export function PhaseLink({
  to,
  enabled = true,
  hint,
  children,
}: {
  to: string;
  enabled?: boolean;
  hint?: string;
  children: ReactNode;
}) {
  if (!enabled) {
    // The reason must be persistent visible page content: keyboard, touch,
    // and screen-reader users cannot rely on a `title` tooltip on an
    // unfocusable element (A11Y-25).
    return (
      <span className="cursor-not-allowed text-slate-600" aria-disabled="true">
        {children}
        {hint ? (
          <span className="ml-1 text-xs text-slate-600">({hint})</span>
        ) : null}
      </span>
    );
  }
  return (
    <Link to={to} className="text-sky-700 hover:underline">
      {children}
    </Link>
  );
}
