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
    return (
      <span
        className="cursor-not-allowed text-slate-600"
        title={hint}
        aria-disabled="true"
      >
        {children}
      </span>
    );
  }
  return (
    <Link to={to} className="text-sky-700 hover:underline">
      {children}
    </Link>
  );
}
