import type { ReactNode } from "react";

const BADGE_CLASS: Record<string, string> = {
  draft: "border-slate-300 bg-slate-100 text-slate-600",
  unpublished: "border-slate-300 bg-slate-50 text-slate-600",
  published: "border-amber-300 bg-amber-50 text-amber-800",
  open: "border-teal-300 bg-teal-50 text-teal-800",
  closed: "border-slate-300 bg-slate-50 text-slate-600",
};

const FALLBACK_CLASS = "border-slate-300 bg-slate-100 text-slate-600";

export function StatusBadge({
  state,
  className = "",
  children,
}: {
  state: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-block whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium ${
        BADGE_CLASS[state] ?? FALLBACK_CLASS
      } ${className}`}
    >
      {children}
    </span>
  );
}
